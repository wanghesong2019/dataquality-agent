"""DiagDBench 诚实版检索评测：query 只带症状文本（不泄漏根因标签）。

背景：eval_diagdbench.py 的「四层」把 root_causes 喂进 prefilter 硬过滤，
而相关集定义恰是根因交集 → P@K 恒 1.0，属循环论证。本脚本纠正：
- query = 症状文本（CaseQuery(text=...)），不带 anomaly_type/root_causes
- relevant = 根因集合有交集（排除自身）
- leave-one-out 正确性：query 视为「库外新案例」，用 candidate_ids 把自身从
  **打分池**里剔除（不只是最终排序），否则 OOD 门控的 max(raw_cos) 恒被自文档
  钉在 1.0、永远不触发——那是 bug 造成的假 no-op。
- 对比：裸 / 裸+OOD门控(min_raw_sim)

诚实边界：DiagDBench 无「断言类型」字段（anomaly_def.Name 就是根因=答案），
故层2 type/dynamics 预过滤无法在此数据上诚实评测——用根因过滤=泄漏。
这里能诚实测的是层3/层4 的 OOD 门控与掩码。

用法：python3 scripts/eval_diagdbench_honest.py [cases.json] [--max-queries N] [--vocab-cap V]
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
from dataquality_agent.rag.query import CaseQuery
from dataquality_agent.rag.retriever import Retriever
from dataquality_agent.rag.tokenizer import tokenize

K = 3


def _root_cause_set(case: dict) -> set[str]:
    return set(case.get("root_causes") or [case.get("type", "")])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", default="/tmp/diagdbench_cases.json", nargs="?")
    ap.add_argument("--max-queries", type=int, default=100)
    ap.add_argument("--vocab-cap", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    cases = [c for c in json.loads(open(args.cases, encoding="utf-8").read()) if c.get("source") == "manual"]
    print(f"manual 案例 {len(cases)} 条")

    word_freq = Counter(w for c in cases for w in tokenize(c["text"]))
    vocab = [w for w, _ in word_freq.most_common(args.vocab_cap)]
    ret = Retriever(build_embedder(vocab))
    ret.index(cases, fold=False)  # DiagDBench 无 table/column 结构化字段，fold 会误坍缩 → 显式关
    all_ids = {c["id"] for c in cases}

    random.seed(args.seed)
    queries = random.sample(cases, min(args.max_queries, len(cases)))

    # 臂：裸 + 若干 OOD 门控阈值
    arms = {"裸": 0.0, "门控0.3": 0.3, "门控0.5": 0.5}
    metrics = {name: {"hit": [], "prec": [], "recall": [], "mrr": [], "reject": []}
               for name in arms}

    for qi, q in enumerate(queries):
        if qi % 25 == 0:
            print(f"  ... {qi}/{len(queries)}", flush=True)
        relevant = {c["id"] for c in cases if c["id"] != q["id"] and (_root_cause_set(c) & _root_cause_set(q))}
        qobj = CaseQuery(text=q["text"])  # 只带症状文本，不泄漏根因
        cids = all_ids - {q["id"]}        # leave-one-out：自身从打分池剔除

        for name, tau in arms.items():
            hits = ret.search(qobj, k=K + 1, candidate_ids=cids, min_raw_sim=tau)
            ids = [h.id for h in hits][:K]
            m = metrics[name]
            if not hits:  # OOD 门控拒识（max 非自 cosine < tau）
                m["reject"].append(1)
                m["hit"].append(0.0)
                m["prec"].append(0.0)
                m["recall"].append(0.0)
                m["mrr"].append(0.0)
            else:
                m["reject"].append(0)
                m["hit"].append(hit_at_k(ids, relevant, K))
                m["prec"].append(precision_at_k(ids, relevant, K))
                m["recall"].append(recall_at_k(ids, relevant, K))
                m["mrr"].append(mrr(ids, relevant))

    print(f"query 数: {len(queries)}，K={K}")
    print(f"{'方式':>8} {'Hit@K':>8} {'P@K':>8} {'Recall@K':>9} {'MRR':>8} {'拒识率':>7}")
    for name in arms:
        m = metrics[name]
        print(f"{name:>8} {sum(m['hit'])/len(m['hit']):>8.3f} {sum(m['prec'])/len(m['prec']):>8.3f} "
              f"{sum(m['recall'])/len(m['recall']):>9.3f} {sum(m['mrr'])/len(m['mrr']):>8.3f} "
              f"{sum(m['reject'])/len(m['reject']):>7.3f}")


if __name__ == "__main__":
    main()
