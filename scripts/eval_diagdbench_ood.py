"""DiagDBench Open-Set OOD 拒识评测（臂 C）：min_raw_sim 门控的 FRR（ID 误拒）/ TRR（OOD 检出）。

ID = 5,000 manual（17 类根因）leave-one-out；OOD = 1,940 incident（自由事故标题，非 17 类）。
对每个 query 算「库中最优匹配的原始 embedder cosine」，扫 min_raw_sim 阈值：
- FRR（ID 误拒率）：ID query 被拒识（max cosine < τ）的比例，应 < 5%。
- TRR（OOD 检出率）：OOD query 被拒识的比例，越高越好。

用法：python3 scripts/eval_diagdbench_ood.py [cases.json] [--max-id 300] [--max-ood 400] [--vocab-cap 1500]
"""
import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dataquality_agent.rag.embedder import build_embedder
from dataquality_agent.rag.retriever import Retriever
from dataquality_agent.rag.tokenizer import tokenize


def _max_cosine(ret, text, candidate_ids):
    """库内候选的最优原始 embedder cosine（不用 RRF 排名，只算 max）。"""
    q_emb = ret.embedder.embed([text])[0]
    docs = [d for d in ret.docs if d["id"] in candidate_ids] if candidate_ids is not None else ret.docs
    if not docs:
        return 0.0
    return max(ret._cosine(q_emb, d["emb"]) for d in docs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", default="/tmp/diagdbench_cases.json", nargs="?")
    ap.add_argument("--max-id", type=int, default=300)
    ap.add_argument("--max-ood", type=int, default=400)
    ap.add_argument("--vocab-cap", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    all_cases = json.loads(open(args.cases, encoding="utf-8").read())
    manual = [c for c in all_cases if c["source"] == "manual"]
    incident = [c for c in all_cases if c["source"] == "incident"]
    print(f"manual {len(manual)} / incident {len(incident)}")

    word_freq = Counter(w for c in manual for w in tokenize(c["text"]))
    vocab = [w for w, _ in word_freq.most_common(args.vocab_cap)]
    ret = Retriever(build_embedder(vocab))
    ret.index(manual, fold=False)
    all_ids = {c["id"] for c in manual}

    random.seed(args.seed)
    id_queries = random.sample(manual, min(args.max_id, len(manual)))
    ood_queries = random.sample(incident, min(args.max_ood, len(incident)))

    # ID：leave-one-out，自身剔除
    id_cos = [_max_cosine(ret, q["text"], all_ids - {q["id"]}) for q in id_queries]
    # OOD：库里无自身，全库匹配
    ood_cos = [_max_cosine(ret, q["text"], all_ids) for q in ood_queries]

    print(f"\nmax-cosine 分布: ID 均值={sum(id_cos)/len(id_cos):.3f}  OOD 均值={sum(ood_cos)/len(ood_cos):.3f}")
    print(f"{'阈值τ':>8} {'FRR(ID误拒)':>12} {'TRR(OOD检出)':>13}")
    for tau in (0.2, 0.3, 0.4, 0.5):
        frr = sum(1 for c in id_cos if c < tau) / len(id_cos)
        trr = sum(1 for c in ood_cos if c < tau) / len(ood_cos)
        print(f"{tau:>8.2f} {frr:>12.3f} {trr:>13.3f}")


if __name__ == "__main__":
    main()
