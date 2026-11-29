"""层1 指纹归一化 / Canonical Case 折叠。

为什么折叠：生产里上游一张表挂掉会连续 N 天每天触发同一条告警，不折叠则 N 条近重复案例把
Top-K 全占满、挤掉其他有参考价值的同类先例。折叠后同构故障归并成一条 + verified_count（频次），
供层4 效用重排用。

为什么签名带 root_cause：入库时案例已含诊断结论，同症状不同根因是两条独立先例，不得合并覆盖
（上月 null_rate 因上游 OOM、本月因字段类型变更）。检索查询侧无 root_cause（见 query.CaseQuery），
与这里不冲突。

保护规则：缺结构化定位字段（table 为空）的样本跳过折叠——防 DiagDBench 等纯文本语料因结构化
字段全空被坍缩成 1 条。
"""
import re

_DATE_DASH_RE = re.compile(r"_(\d{4}_\d{2}_\d{2})(?:_\d{1,2})?$")
_DATE_NUM_RE = re.compile(r"_(\d{8}|\d{6}|\d{4})(?:_\d{1,2})?$")
_RUN_RE = re.compile(r"_\d{1,2}$")


def normalize_table(table: str) -> str:
    """把日期/运行批次后缀归一成占位符。

    - 日期（含可选运行批次）：orders_20261129 / orders_2026_11_29 / fact_202401(年月) / ods_2024(年) → *_<DATE>
    - 纯运行批次：orders_0 / orders_42 → *_<RUN>

    注：4 位数字后缀默认判为年份分区（数仓表名里 4 位后缀绝大多数是年份，4 位运行批次号极罕见）。
    """
    table = _DATE_DASH_RE.sub("_<DATE>", table)
    table = _DATE_NUM_RE.sub("_<DATE>", table)
    table = _RUN_RE.sub("_<RUN>", table)
    return table


def canonical_key(case: dict) -> str:
    """标准故障模式签名 = 类型|规范化表名|列|dynamics|分桶|根因。"""
    typ = case.get("type", "")
    table = normalize_table(case.get("table", ""))
    column = case.get("column") or ""
    dynamics = case.get("dynamics", "")
    probe_bucket = case.get("probe_bucket", "") or (case.get("probe_features") or {}).get("deviation_level", "")
    root_cause = case.get("root_cause", "")
    return f"{typ}|{table}|{column}|{dynamics}|{probe_bucket}|{root_cause}"


def fold_cases(cases: list[dict]) -> list[dict]:
    """把同签名案例折叠成一条代表（保留首次出现的 id/text）+ verified_count。

    - 缺 `table` 的样本跳过折叠、原样保留（保护规则）。
    - `verified_count` 累计被折叠条数（含首条 = 1）。
    - `last_seen_ts` 取组内最大 `timestamp`；无 timestamp 则不产出该键（保持确定性、可测）。
    """
    folded: list[dict] = []
    index: dict[str, int] = {}  # canonical_key -> 结果位置
    for c in cases:
        if not c.get("table"):
            folded.append(dict(c))
            continue
        key = canonical_key(c)
        if key in index:
            rep = folded[index[key]]
            rep["verified_count"] += 1
            ts = c.get("timestamp")
            if ts is not None and (rep.get("last_seen_ts") is None or ts > rep["last_seen_ts"]):
                rep["last_seen_ts"] = ts
        else:
            index[key] = len(folded)
            new = dict(c)
            new["verified_count"] = 1
            if c.get("timestamp") is not None:
                new["last_seen_ts"] = c["timestamp"]
            folded.append(new)
    return folded
