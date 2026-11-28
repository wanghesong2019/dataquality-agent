"""噪声放大下的召回鲁棒性评测：四层防噪 vs 裸 BM25+dense 在 10×/100×/1000× 噪声下不塌。

用法：cd 项目根 && python3 scripts/run_noise_robustness_eval.py

对比维度：
- 裸：只按案例 text 走 BM25+dense RRF（无预过滤、无拒识）。
- 四层：build_query(结构化) → prefilter(type/dynamics 硬过滤 + 血缘分级回退) → search(candidate_ids)。

指标：Hit@K（真相关进没进 top-K）、Precision@K（top-K 里真相关占比）、Recall@K、OOD FPR（全新未知故障误召回率）。

min_raw_sim 说明：OOD 拒识阈值依赖 embedding 模型量级（BGE-M3 稠密 → ~0.45；词袋 fallback →
余弦更稀疏）。本 demo 用词袋，pipeline 里 min_raw_sim=0.0（不拒识），OOD 拒识由 prefilter 的
type 硬过滤兜底（全新 type → candidate_ids 空 → 返回空）。阈值标定见 spec §评测。
"""
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dataquality_agent.data.lineage import Lineage
from dataquality_agent.eval.retrieval import hit_at_k, ood_fpr, precision_at_k, recall_at_k
from dataquality_agent.models import Anomaly
from dataquality_agent.rag.cases import CASES
from dataquality_agent.rag.embedder import build_embedder
from dataquality_agent.rag.noise import generate_noise_cases
from dataquality_agent.rag.prefilter import prefilter
from dataquality_agent.rag.query import build_query
from dataquality_agent.rag.retriever import Retriever
from dataquality_agent.rag.tokenizer import tokenize

K = 3
_CLIFF_TYPES = {"volume", "freshness", "distribution", "lineage_break", "schema_drift"}


class CombinedLineage:
    """真实血缘（Olist 真实表）+ 合成血缘（虚拟噪声表）合并，供 prefilter 查两种表的上游。"""

    def __init__(self, real, synthetic):
        self._real = real
        self._syn = synthetic

    def upstream(self, table):
        try:
            real = list(self._real.upstream(table) or [])
        except Exception:
            real = []
        return real + list(self._syn.upstream(table))


def _schema_from_cases() -> dict:
    schema: dict = OrderedDict()
    for c in CASES:
        t = c.get("table", "")
        col = c.get("column") or ""
        if t:
            schema.setdefault(t, set()).add(col)
    return {t: [x for x in cols if x] for t, cols in schema.items()}


def _retriever(positives: list[dict], noise: list[dict]) -> Retriever:
    all_cases = positives + noise
    vocab = sorted({w for c in all_cases for w in tokenize(c["text"])})
    r = Retriever(build_embedder(vocab))
    r.index(all_cases)
    return r


def _query(case: dict):
    layer = "l1" if case.get("type") in _CLIFF_TYPES else "l0"
    a = Anomaly(type=case.get("type", ""), table=case.get("table", ""),
                column=case.get("column"), layer=layer)
    return build_query(a)


def main() -> None:
    schema = _schema_from_cases()
    positives = [c for c in CASES if c.get("type")]
    print(f"案例库 {len(CASES)} 条（正样本 {len(positives)} 条）")
    print(f"{'比例':>6} {'模式':>16} {'方式':>5} {'Hit@3':>7} {'P@3':>7} {'Recall@3':>9} {'OOD FPR':>8}")

    for ratio in (10, 100, 1000):
        for mode in ("random", "surface_similar"):
            n_noise = len(positives) * ratio
            noise, syn_lineage = generate_noise_cases(schema, n_noise, mode)
            lineage = CombinedLineage(Lineage(), syn_lineage)
            r = _retriever(positives, noise)

            for way in ("裸", "四层"):
                hits, precs, recalls = [], [], []
                for case in positives:
                    q = _query(case)
                    if way == "四层":
                        candidate_ids, _tier = prefilter(r.docs, q, lineage, min_candidates=K)
                        results = r.search(q, k=K, candidate_ids=candidate_ids, min_raw_sim=0.0)
                    else:
                        results = r.search(q.text, k=K)  # 同一派生 query 文本，公平对比
                    ids = [h.id for h in results]
                    rel = {case["id"]}
                    hits.append(hit_at_k(ids, rel, K))
                    precs.append(precision_at_k(ids, rel, K))
                    recalls.append(recall_at_k(ids, rel, K))

                # OOD：全新未知故障（type 不在案例库），四层应拒识、裸会误召回
                ood_hits = []
                for oq in ("实时指标突刺", "加密字段格式损坏"):
                    if way == "四层":
                        oq_q = build_query(Anomaly(type="phantom", table="dws_metrics", column="gmv", layer="l1"))
                        cids, _ = prefilter(r.docs, oq_q, lineage, min_candidates=K)
                        res = r.search(oq_q, k=K, candidate_ids=cids, min_raw_sim=0.0)
                    else:
                        res = r.search(oq, k=K)
                    ood_hits.append([h.id for h in res])

                print(f"{ratio:>5}× {mode:>16} {way:>5} "
                      f"{sum(hits) / len(hits):>7.3f} "
                      f"{sum(precs) / len(precs):>7.3f} "
                      f"{sum(recalls) / len(recalls):>9.3f} "
                      f"{ood_fpr(ood_hits):>8.3f}")


if __name__ == "__main__":
    main()
