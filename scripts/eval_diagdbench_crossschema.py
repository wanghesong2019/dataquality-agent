"""DiagDBench 跨 Schema 泛化评测（臂 B）：Leave-One-Schema-Out，验层3 掩码跨表名词汇。

用 TPC-H(tpch_1) + TPC-DS(tpcds_1) 建库，拿 IMDB(imdb) 当 query；relevant = 根因集合有交集。
裸检索会过拟合 tpch 的 orders/lineitem vs imdb 的 movie_info/cast_info 等表名词汇；
mask_tokens 把表名归一成 target_table，抹平 Schema 差异。

用法：python3 scripts/eval_diagdbench_crossschema.py [cases.json] [--max-queries 200] [--vocab-cap 1500]
"""
import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dataquality_agent.eval.retrieval import hit_at_k, precision_at_k
from dataquality_agent.rag.embedder import build_embedder
from dataquality_agent.rag.query import CaseQuery
from dataquality_agent.rag.retriever import Retriever
from dataquality_agent.rag.tokenizer import tokenize

K = 3

# 三套 schema 的表名（公开 schema 知识，去掉 title/name/customer/item 等既是表名又是通用词的高频词）
_TABLE_NAMES = {
    "lineitem", "orders", "supplier", "partsupp", "part", "nation", "region",  # tpch
    "store_sales", "store_returns", "catalog_sales", "catalog_returns", "web_sales", "web_returns",
    "inventory", "date_dim", "time_dim", "customer_demographics", "household_demographics",
    "warehouse", "ship_mode", "call_center", "catalog_page", "customer_address", "income_band",
    "promotion", "web_page", "web_site",  # tpcds
    "cast_info", "movie_info", "movie_keyword", "movie_info_idx", "aka_name", "aka_title",
    "char_name", "company_name", "complete_cast", "info_type", "keyword", "kind_type", "link_type",
    "movie_companies", "movie_link", "person_info", "role_type",  # imdb
}


def _root_cause_set(case: dict) -> set[str]:
    return set(case.get("root_causes") or [case.get("type", "")])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", default="/tmp/diagdbench_cases.json", nargs="?")
    ap.add_argument("--max-queries", type=int, default=200)
    ap.add_argument("--vocab-cap", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    all_cases = json.loads(open(args.cases, encoding="utf-8").read())
    build = [c for c in all_cases if c["source"] == "manual" and c["schema"] in ("tpch_1", "tpcds_1")]
    query = [c for c in all_cases if c["source"] == "manual" and c["schema"] == "imdb"]
    print(f"build(tpch+tpcds) {len(build)} / query(imdb) {len(query)}")

    word_freq = Counter(w for c in build for w in tokenize(c["text"]))
    vocab = [w for w, _ in word_freq.most_common(args.vocab_cap)]

    random.seed(args.seed)
    queries = random.sample(query, min(args.max_queries, len(query)))
    all_build_ids = {c["id"] for c in build}

    metrics = {"裸": {"hit": [], "prec": []}, "掩码": {"hit": [], "prec": []}}
    for name, mask_schema in (("裸", None), ("掩码", {"tables": _TABLE_NAMES, "columns": set()})):
        ret = Retriever(build_embedder(vocab), mask_schema=mask_schema)
        ret.index(build, fold=False)
        for qi, q in enumerate(queries):
            if qi % 50 == 0:
                print(f"  [{name}] {qi}/{len(queries)}", flush=True)
            relevant = {c["id"] for c in build if _root_cause_set(c) & _root_cause_set(q)}
            if not relevant:
                continue
            hits = ret.search(CaseQuery(text=q["text"]), k=K + 1, candidate_ids=all_build_ids)
            ids = [h.id for h in hits][:K]
            metrics[name]["hit"].append(hit_at_k(ids, relevant, K))
            metrics[name]["prec"].append(precision_at_k(ids, relevant, K))

    print(f"\nquery 数: {len(queries)}，K={K}（Leave-One-Schema-Out: tpch+tpcds 建库, imdb 查询）")
    print(f"{'方式':>6} {'Hit@K':>8} {'P@K':>8}")
    for name in ("裸", "掩码"):
        m = metrics[name]
        print(f"{name:>6} {sum(m['hit'])/len(m['hit']):>8.3f} {sum(m['prec'])/len(m['prec']):>8.3f}")


if __name__ == "__main__":
    main()
