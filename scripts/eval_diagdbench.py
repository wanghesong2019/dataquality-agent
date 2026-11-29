"""DiagDBench 根因级检索评测（**已废弃**）。

把 root_causes（=根因=答案）喂进 prefilter 硬过滤，而相关集定义恰是根因交集 → P@K 恒 1.0，
属循环论证。CaseQuery 现已删除 root_causes 字段（见 query.py），本脚本无法再运行。
诚实版评测以 `scripts/eval_diagdbench_honest.py` 为准（query 只带症状文本）。

用法：cd 项目根 && python3 scripts/eval_diagdbench.py [cases.json] [--max-queries N]
"""
import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dataquality_agent.eval.retrieval import hit_at_k, mrr, precision_at_k, recall_at_k
from dataquality_agent.rag.embedder import build_embedder
from dataquality_agent.rag.prefilter import prefilter
from dataquality_agent.rag.query import CaseQuery
from dataquality_agent.rag.retriever import Retriever
from dataquality_agent.rag.tokenizer import tokenize

K = 3


class _NoopLineage:
    def upstream(self, table):
        return []


def _root_cause_set(case: dict) -> set[str]:
    return set(case.get("root_causes") or [case.get("type", "")])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", default="/tmp/diagdbench_cases.json", nargs="?")
    ap.add_argument("--max-queries", type=int, default=400)
    ap.add_argument("--vocab-cap", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    cases = [c for c in json.loads(open(args.cases, encoding="utf-8").read()) if c.get("source") == "manual"]
    print(f"manual 案例 {len(cases)} 条")

    # 词表截断到高频词，控制 bag-of-words 向量维度（brute-force cosine 的 O(N·D) 代价）
    word_freq = Counter(w for c in cases for w in tokenize(c["text"]))
    vocab = [w for w, _ in word_freq.most_common(args.vocab_cap)]
    ret = Retriever(build_embedder(vocab))
    ret.index(cases)

    random.seed(args.seed)
    queries = random.sample(cases, min(args.max_queries, len(cases)))

    metrics = {"裸": {"hit": [], "prec": [], "recall": [], "mrr": []},
               "四层": {"hit": [], "prec": [], "recall": [], "mrr": []}}
    by_id = {c["id"]: c for c in cases}

    for qi, q in enumerate(queries):
        if qi % 10 == 0:
            print(f"  ... {qi}/{len(queries)}", flush=True)
        relevant = {c["id"] for c in cases if c["id"] != q["id"] and (_root_cause_set(c) & _root_cause_set(q))}
        qobj = CaseQuery(text=q["text"], anomaly_type=q["type"], root_causes=q["root_causes"], dynamics="snapshot")

        # 裸：只按 text 检索
        bare = ret.search(q["text"], k=K + 1)
        # 四层：prefilter 根因硬过滤 + candidate_ids 掩码
        cids, _tier = prefilter(ret.docs, qobj, _NoopLineage(), min_candidates=K)
        four = ret.search(qobj, k=K + 1, candidate_ids=cids)

        for name, hits in (("裸", bare), ("四层", four)):
            ids = [h.id for h in hits if h.id != q["id"]][:K]  # leave-one-out
            m = metrics[name]
            m["hit"].append(hit_at_k(ids, relevant, K))
            m["prec"].append(precision_at_k(ids, relevant, K))
            m["recall"].append(recall_at_k(ids, relevant, K))
            m["mrr"].append(mrr(ids, relevant))

    print(f"query 数: {len(queries)}，K={K}")
    print(f"{'方式':>5} {'Hit@K':>8} {'P@K':>8} {'Recall@K':>9} {'MRR':>8}")
    for name in ("裸", "四层"):
        m = metrics[name]
        print(f"{name:>5} {sum(m['hit'])/len(m['hit']):>8.3f} {sum(m['prec'])/len(m['prec']):>8.3f} "
              f"{sum(m['recall'])/len(m['recall']):>9.3f} {sum(m['mrr'])/len(m['mrr']):>8.3f}")


if __name__ == "__main__":
    main()
