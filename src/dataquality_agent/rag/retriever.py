"""混合检索（embedder 相似度 + BM25 稀疏）→ RRF 融合，返回 CaseHit。

「embedder」是抽象接口：BagOfWordsEmbedder=词汇级词袋、OpenAIEmbedder=BGE-M3 语义级，由
build_embedder 按 env 决定（EMBEDDING_BASE_URL/EMBEDDING_MODEL）。RRF 融合的是「embedder 余弦
（可能是词汇级、也可能是语义级）+ BM25 精确匹配」，不夸大互补性。

search 的升级点（四层防噪的检索侧）：
1. 结构化 query：接受 CaseQuery（含 type/table/dynamics/probe_features），也兼容裸 str（包成
   CaseQuery(text=...)）——cases 专职 Agent 的 LLM 仍写自由文本。
2. candidate_ids 布尔掩码：prefilter 先砍出候选集，这里只对候选集内的 docs 算 cosine/BM25，
   查询期不重编码/不重建 BM25（embedder 向量与 BM25 词频在 index() 时已缓存好）。
3. min_raw_sim 拒识（OOD 兜底）：先算原始 embedder cosine，若最大余弦 < min_raw_sim 直接返回空，
   触发零样本第一性原理诊断。**不能用 RRF 排名分做阈值**——RRF 是纯排名融合，第 1 名分数恒定，
   与原始相似度量级无关，拿它拒识会让 OOD 永远放行。
4. mask_schema 变量掩码（层3）：index/search 时把表名/列名归一成占位符，对齐「症状机制」而非
   「业务名词」；不传则跳过（向后兼容）。CaseHit.text 仍返回原文。
"""
import math

from dataquality_agent.rag.canonical import fold_cases
from dataquality_agent.rag.embedder import Embedder
from dataquality_agent.rag.mask import mask_tokens
from dataquality_agent.rag.query import CaseHit, CaseQuery
from dataquality_agent.rag.tokenizer import tokenize


class Retriever:
    """案例检索器：embedder 相似度 + BM25 两路召回，RRF 融合排序。"""

    def __init__(self, embedder: Embedder, rrf_k: int = 60, bm25_k1: float = 1.5,
                 bm25_b: float = 0.75, mask_schema: dict | None = None):
        self.embedder = embedder
        self.rrf_k = rrf_k
        self.bm25_k1 = bm25_k1
        self.bm25_b = bm25_b
        self.mask_schema = mask_schema
        self.docs: list[dict] = []
        self._df: dict[str, int] = {}  # term -> 包含该 term 的文档数（IDF 用）
        self._avgdl: float = 0.0       # 平均文档长度（BM25 长度归一化用）

    def _mask(self, text: str, target_column: str | None = None) -> str:
        """按 mask_schema 掩码 text；未配 schema 时原样返回。"""
        if not self.mask_schema:
            return text
        return mask_tokens(text, self.mask_schema.get("tables", set()),
                           self.mask_schema.get("columns", set()), target_column=target_column)

    def index(self, cases: list[dict], fold: bool = True) -> None:
        """cases: [{id, text, type?, root_cause?, table?, column?}]。建索引时顺带缓存 embedder 向量、
        BM25 词频，以及 type/root_cause/table/column 元数据（search 返回 CaseHit 用）。

        fold=True（默认）先做层1 折叠（近重复案例归并 + verified_count）；消融实验对比
        「有/无层1」或 DiagDBench 等无结构化字段语料时显式传 fold=False。

        掩码（若配 mask_schema）只作用于「算向量/词频」的副本，doc.text 仍存原文（CaseHit 返原文）。
        """
        if fold:
            cases = fold_cases(cases)
        masked = [self._mask(c["text"]) for c in cases]
        vecs = self.embedder.embed(masked)
        tokenized = [tokenize(t) for t in masked]
        self._df = {}
        for toks in tokenized:
            for t in set(toks):
                self._df[t] = self._df.get(t, 0) + 1
        self._avgdl = (sum(len(t) for t in tokenized) / len(tokenized)) if tokenized else 0.0
        self.docs = [
            {
                "id": c["id"], "text": c["text"], "emb": v, "tokens": toks,
                "type": c.get("type", ""), "root_cause": c.get("root_cause", ""),
                "table": c.get("table", ""), "column": c.get("column"),
                "dynamics": c.get("dynamics", ""),
                "verified_count": c.get("verified_count", 0),
                "verified_resolved": c.get("verified_resolved", False),
                "rejected_count": c.get("rejected_count", 0),
            }
            for c, v, toks in zip(cases, vecs, tokenized)
        ]

    def search(self, query: CaseQuery | str, k: int = 3,
               candidate_ids: set[str] | None = None,
               min_raw_sim: float = 0.0,
               filtered_by: str = "") -> list[CaseHit]:
        if isinstance(query, str):
            query = CaseQuery(text=query)
        q_text = self._mask(query.text, target_column=query.column)
        q_emb = self.embedder.embed([q_text])[0]
        q_tokens = tokenize(q_text)

        # candidate_ids 布尔掩码：只对候选集内的 docs 算分（查询期不重编码）
        docs = self.docs if candidate_ids is None else [d for d in self.docs if d["id"] in candidate_ids]
        if not docs:
            return []

        # 原始 embedder cosine（OOD 拒识用）：先于 RRF，阈值校验原始相似度量级
        raw_cos = [self._cosine(q_emb, d["emb"]) for d in docs]
        if max(raw_cos) < min_raw_sim:
            return []

        emb = [(d["id"], c) for d, c in zip(docs, raw_cos)]
        sparse = [(d["id"], self._bm25(q_tokens, d["tokens"])) for d in docs]
        ranked_ids = self._rrf(emb, sparse, k)

        by_id = {d["id"]: d for d in docs}
        cos_by_id = dict(emb)  # score 存原始 embedder cosine（可解释 [0,1]，RRF 只用于排序）
        return [
            CaseHit(
                id=i, text=by_id[i]["text"], type=by_id[i]["type"],
                root_cause=by_id[i]["root_cause"], table=by_id[i]["table"],
                column=by_id[i]["column"], score=cos_by_id.get(i, 0.0),
                filtered_by=filtered_by,
                verified_count=by_id[i].get("verified_count", 0),
                verified_resolved=by_id[i].get("verified_resolved", False),
                rejected_count=by_id[i].get("rejected_count", 0),
            )
            for i in ranked_ids
        ]

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a)) or 1.0
        nb = math.sqrt(sum(x * x for x in b)) or 1.0
        return dot / (na * nb)

    def _bm25(self, q_tokens: list[str], doc_tokens: list[str]) -> float:
        """标准 BM25：IDF × 词频饱和 + 文档长度归一化（k1/b 参数）。"""
        if not doc_tokens or not self.docs:
            return 0.0
        n_docs = len(self.docs)
        dl = len(doc_tokens)
        avgdl = max(self._avgdl, 1.0)
        score = 0.0
        for q in q_tokens:
            df = self._df.get(q, 0)
            if df == 0:
                continue
            idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
            tf = doc_tokens.count(q)
            denom = tf + self.bm25_k1 * (1 - self.bm25_b + self.bm25_b * dl / avgdl)
            score += idf * (tf * (self.bm25_k1 + 1.0)) / denom
        return score

    def _rrf(self, dense, sparse, k: int) -> list[str]:
        # Reciprocal Rank Fusion：score = Σ 1/(k + rank)
        dense_sorted = [i for i, _ in sorted(dense, key=lambda x: -x[1])]
        sparse_sorted = [i for i, _ in sorted(sparse, key=lambda x: -x[1])]
        dr = {i: r + 1 for r, i in enumerate(dense_sorted)}
        sr = {i: r + 1 for r, i in enumerate(sparse_sorted)}
        fused = {}
        for i in set(dr) | set(sr):
            fused[i] = 1.0 / (self.rrf_k + dr.get(i, 10 ** 6)) + 1.0 / (self.rrf_k + sr.get(i, 10 ** 6))
        return sorted(fused, key=fused.get, reverse=True)[:k]
