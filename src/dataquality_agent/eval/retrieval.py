"""检索评测：Recall@K / MRR（证明检索链路靠谱，不只是"感觉能找到"）。"""


def recall_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """Recall@K：检索结果前 k 个里命中了多少相关文档（召回覆盖）。"""
    if not relevant_ids:
        return 0.0
    return len(set(retrieved_ids[:k]) & relevant_ids) / len(relevant_ids)


def mrr(retrieved_ids: list[str], relevant_ids: set[str]) -> float:
    """MRR：第一个相关文档排名的倒数（越靠前越接近 1，没命中 = 0）。"""
    for i, doc_id in enumerate(retrieved_ids, 1):
        if doc_id in relevant_ids:
            return 1.0 / i
    return 0.0


def hit_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """Hit@K：真相关是否进入 top-K（噪声下更严格的召回，0/1）。"""
    return 1.0 if set(retrieved_ids[:k]) & relevant_ids else 0.0


def precision_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """Precision@K：top-K 里真相关占比（直接测「噪声有没有顶掉真相关」）。"""
    top = retrieved_ids[:k]
    if not top:
        return 0.0
    return len(set(top) & relevant_ids) / len(top)


def ood_fpr(retrieved_per_query: list[list[str]]) -> float:
    """OOD 误召回率：返回非空命中的 OOD query 占比（理想为 0 = 全部拒识）。"""
    if not retrieved_per_query:
        return 0.0
    return sum(1 for r in retrieved_per_query if r) / len(retrieved_per_query)


def _rid(r) -> str:
    """从检索命中（CaseHit 或 dict）取出 id，兼容两种返回类型。"""
    return r.id if hasattr(r, "id") else r["id"]


def evaluate_retrieval(retriever, queries, k: int = 3) -> dict:
    """端到端检索评测：对每条 query 跑 retriever.search，算 Recall@K / MRR，报平均。

    把 recall_at_k/mrr 从「纯函数」接到真实 retriever 上，回答「案例检索到底能不能找到对的案例」。
    queries: [{query, relevant}]；relevant 为应命中的 case id。
    """
    recalls, mrrs = [], []
    for q in queries:
        ids = [_rid(r) for r in retriever.search(q["query"], k=k)]
        rel = {q["relevant"]}
        recalls.append(recall_at_k(ids, rel, k))
        mrrs.append(mrr(ids, rel))
    n = len(queries)
    return {
        "recall_at_k": sum(recalls) / n if n else 0.0,
        "mrr": sum(mrrs) / n if n else 0.0,
    }
