"""把 DiagDBench Train.zip 转成 DQAgent 案例库（data/diagdbench_cases.json）。

每个样本目录 Train/{MySQL|PostgreSQL}/{idx}/ 下：
- user_issue_description.txt → text（症状描述）
- anomaly_definition.json → anomaly_def.Name（根因，单根因或 "A + B" 多根因）
- config.json → dbms / database_name（schema）

案例 schema（对齐现有 case dict，多根因用 root_causes 列表 + 集合交集）：
{id, text, type, root_causes, dbms, schema}
- type = 完整根因名（单根因一个词、多根因 "A + B"）
- root_causes = 拆开的单根因列表（prefilter 集合交集用）

用法：python3 scripts/build_diagdbench_cases.py /path/to/Train.zip /path/to/output.json
"""
import collections
import json
import sys
import zipfile


def parse_root_causes(name: str) -> list[str]:
    """把 "A + B + C" 拆成单根因列表（去空白）。"""
    return [p.strip() for p in name.split("+") if p.strip()]


def build_cases(zip_path: str) -> list[dict]:
    cases: list[dict] = []
    with zipfile.ZipFile(zip_path) as z:
        names = sorted(n for n in z.namelist() if n.endswith("/user_issue_description.txt"))
        for n in names:
            d = n.rsplit("/", 1)[0]  # Train/MySQL/0
            dbms, idx = d.split("/")[1], d.split("/")[2]
            text = z.read(n).decode("utf-8", "ignore").strip()
            ad = json.loads(z.read(f"{d}/anomaly_definition.json").decode("utf-8", "ignore"))
            cfg = json.loads(z.read(f"{d}/config.json").decode("utf-8", "ignore"))
            # 两种来源：manual-guided（anomaly_def.Name = 17 类根因）vs incident-guided（Name = 自由事故标题）
            if "anomaly_def" in ad:
                name = ad["anomaly_def"]["Name"]
                source = "manual"
            else:
                name = ad["Name"]
                source = "incident"
            cases.append({
                "id": f"{dbms.lower()}_{idx}",
                "text": text,
                "type": name,
                "root_causes": parse_root_causes(name),
                "source": source,
                "dbms": dbms,
                "schema": cfg.get("database_name", ""),
            })
    return cases


def main() -> None:
    if len(sys.argv) != 3:
        print("usage: python3 build_diagdbench_cases.py <Train.zip> <output.json>")
        sys.exit(2)
    zip_path, out_path = sys.argv[1], sys.argv[2]
    cases = build_cases(zip_path)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cases, f, ensure_ascii=False, indent=1)

    # —— 分布统计 ——
    manual = [c for c in cases if c["source"] == "manual"]
    incident = [c for c in cases if c["source"] == "incident"]
    single = [c for c in manual if len(c["root_causes"]) == 1]
    multi = [c for c in manual if len(c["root_causes"]) > 1]
    cat_count = collections.Counter()
    for c in manual:
        for rc in c["root_causes"]:
            cat_count[rc] += 1
    print(f"总样本: {len(cases)}")
    print(f"  manual-guided: {len(manual)}（单根因 {len(single)} + 多根因 {len(multi)}）")
    print(f"  incident-guided: {len(incident)}（自由事故标题，非17类根因）")
    print(f"dbms 分布: {dict(collections.Counter(c['dbms'] for c in cases))}")
    print(f"schema 分布: {dict(collections.Counter(c['schema'] for c in cases))}")
    print("=== manual 根因类别分布（含多根因展开） ===")
    for cat, cnt in cat_count.most_common():
        print(f"  {cnt:>5}  {cat}")
    print("=== 单根因(single)类别分布 ===")
    single_cat = collections.Counter(c["type"] for c in single)
    for cat, cnt in single_cat.most_common():
        print(f"  {cnt:>5}  {cat}")


if __name__ == "__main__":
    main()
