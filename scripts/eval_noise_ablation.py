"""噪声消融评测（臂 A）：层2 type 硬过滤的剪枝效能 + 四层全链路在对抗噪声下的 P@K 鲁棒性。

两层机制分开测，避免「血缘窄化」污染「剪枝」指标：
- **剪枝（NPR / Oracle Recall）** 在 type+dynamics 硬过滤结果上测：同表异因噪声被 type 剪掉、
  同 type 真样本被保留（Oracle Recall 应 =1.0）。
- **排序（P@K）** 在完整四层链路（prefilter + search + rerank）上测，对比裸检索在噪声下的坍缩。

用法：python3 scripts/eval_noise_ablation.py [--tables 8] [--noise-mult 10,100,1000] [--seed 0]
"""
import argparse
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dataquality_agent.eval.noise_metrics import noise_pruning_rate, oracle_recall, retention_rate
from dataquality_agent.eval.retrieval import precision_at_k
from dataquality_agent.rag.embedder import build_embedder
from dataquality_agent.rag.noise import SyntheticLineage, _synthesize_warehouse, generate_hard_negatives
from dataquality_agent.rag.prefilter import _case_dynamics, prefilter
from dataquality_agent.rag.query import CaseQuery
from dataquality_agent.rag.retriever import Retriever
from dataquality_agent.rag.tokenizer import tokenize
from dataquality_agent.rag.utility import rerank

K = 3
_TYPES = ["duplicate", "orphan", "null_rate", "value_range", "freshness", "schema_drift"]
_ROOT_CAUSES = ["脏数据注入", "上游任务失败", "上游数据延迟", "schema变更", "ETL逻辑变更"]


def build_real_cases(n_tables: int):
    """结构化合成正样本库：type × table 网格，每格一条，带模拟血缘。"""
    tables, dag = _synthesize_warehouse(80)
    tables = tables[:n_tables]
    cases = []
    i = 0
    for table in tables:
        for typ in _TYPES:
            col = table["columns"][0] if table["columns"] else "c"
            cases.append({
                "id": f"real_{i}",
                "text": f"{table['table']}.{col} {typ} 异常，根因{_ROOT_CAUSES[i % len(_ROOT_CAUSES)]}",
                "type": typ,
                "table": table["table"],
                "column": col,
                "root_cause": _ROOT_CAUSES[i % len(_ROOT_CAUSES)],
                "dynamics": "cliff" if typ in {"freshness", "schema_drift"} else "snapshot",
            })
            i += 1
    return cases, SyntheticLineage(dag)


def _hard_ids(docs, qobj) -> set[str]:
    """层2 type+dynamics 硬过滤结果（剪枝效能在此测，血缘窄化不掺入）。"""
    return {d["id"] for d in docs if d.get("type") == qobj.anomaly_type and _case_dynamics(d) == qobj.dynamics}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tables", type=int, default=8)
    ap.add_argument("--noise-mult", default="10,100,1000")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    random.seed(args.seed)
    cases, lineage = build_real_cases(args.tables)
    print(f"正样本 {len(cases)} 条（{len(_TYPES)} type × {args.tables} 表）")

    word_freq = {}
    for c in cases:
        for w in tokenize(c["text"]):
            word_freq[w] = word_freq.get(w, 0) + 1
    vocab = sorted(word_freq)

    def _relevant(q):
        return {c["id"] for c in cases if c["id"] != q["id"] and c["type"] == q["type"]}

    def _run(ret, all_ids, noise_ids):
        """返回 (bare P@K 列表, four P@K 列表, hard 候选列表, relevant 列表)。"""
        p_bare, p_four, hard_list, rel_list = [], [], [], []
        for q in cases:
            relevant = _relevant(q)
            if not relevant:
                continue
            qobj = CaseQuery(text=q["text"], anomaly_type=q["type"], table=q["table"],
                             column=q["column"], dynamics=q.get("dynamics", "snapshot"))
            hard = _hard_ids(ret.docs, qobj)
            # 裸：只按 text 检索，自身剔除
            bare = ret.search(qobj, k=K, candidate_ids=all_ids - {q["id"]})
            # 四层：prefilter → search → rerank，自身剔除
            cids, tier = prefilter(ret.docs, qobj, lineage, min_candidates=K)
            if tier == "no_type_match":
                four_ids = []
            else:
                four = ret.search(qobj, k=K, candidate_ids=cids - {q["id"]}, filtered_by=tier)
                four = rerank(four, qobj, lineage)
                four_ids = [h.id for h in four]
            p_bare.append(precision_at_k([h.id for h in bare], relevant, K))
            p_four.append(precision_at_k(four_ids, relevant, K))
            hard_list.append(hard)
            rel_list.append(relevant)
        return p_bare, p_four, hard_list, rel_list

    # 干净集基线
    ret = Retriever(build_embedder(vocab))
    ret.index(cases, fold=False)
    all_real = {c["id"] for c in cases}
    base_bare, base_four, _, _ = _run(ret, all_real, set())
    clean_bare = sum(base_bare) / len(base_bare)
    clean_four = sum(base_four) / len(base_four)
    print(f"\n干净集 P@{K}: 裸={clean_bare:.3f}  四层={clean_four:.3f}")

    print(f"\n{'噪声':>8} {'方式':>5} {'P@K':>7} {'NPR':>7} {'OracleRecall':>12} {'P@K保留率':>9}")
    for mult in [int(m) for m in args.noise_mult.split(",")]:
        n_noise = len(cases) * mult
        noise = generate_hard_negatives(cases, {}, lineage, n_noise, "same_table_diff_type")
        noise_ids = {c["id"] for c in noise}

        ret = Retriever(build_embedder(vocab))
        ret.index(cases + noise, fold=False)
        all_ids = {c["id"] for c in cases + noise}

        p_bare, p_four, hard_list, rel_list = _run(ret, all_ids, noise_ids)
        bare = sum(p_bare) / len(p_bare)
        four = sum(p_four) / len(p_four)
        npr = sum(noise_pruning_rate(noise_ids, h) for h in hard_list) / len(hard_list)
        orec = oracle_recall(hard_list, rel_list)
        print(f"{mult:>8}x {'裸':>5} {bare:>7.3f} {'-':>7} {'-':>12} {retention_rate(bare, clean_bare):>9.3f}")
        print(f"{mult:>8}x {'四层':>5} {four:>7.3f} {npr:>7.3f} {orec:>12.3f} {retention_rate(four, clean_four):>9.3f}")


if __name__ == "__main__":
    main()
