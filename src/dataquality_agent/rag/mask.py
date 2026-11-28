"""变量掩码（mask_tokens）：把业务标识符（表名/列名/日期/长数字 ID）替换成自然词占位符。

为什么需要它：检索的 query 和案例 text 若保留具体表名/列名/日期/业务 ID，BM25 和稠密向量会
过拟合到特定业务名词——「orders 主键重复」和「payments 主键重复」本是同构故障，却因表名不同
被算成不相似。掩码把它们归一成类型占位符，让模型对齐「症状机制」而非「业务名词」。

两个关键设计（评审踩坑后确定）：
1. 上下文敏感（防误杀通用词）：status/type/id/state/date/price 这类既是列名又是高频英文词，
   盲目全量替换会把 "job status failed" 毁容成 "job target_col failed"，反而破坏语义。
   所以只有「带下划线/驼峰的专有列名」「被反引号/表前缀包裹的标识符」「当前目标列」才掩码。
2. 占位符用自然英文词（target_table/target_col/date_val/id_val），不用 <TABLE> 尖括号——
   尖括号会被稠密向量模型的 BPE 切碎成无意义子词，拉低语义相似度。

长词优先：按长度降序替换表名/列名，避免 "orders" 先命中 "order_items" 的前缀留下 "items"。
"""
import re

# 单个通用英文词：既是常见列名、又是根因描述高频词，裸形式不掩码
_COMMON_WORDS = {"id", "type", "status", "state", "date", "price", "name", "value", "key"}

# 自然词占位符（对 embedding 友好）
_TABLE_PLACEHOLDER = "target_table"
_COLUMN_PLACEHOLDER = "target_col"
_DATE_PLACEHOLDER = "date_val"
_ID_PLACEHOLDER = "id_val"


def _is_proper(name: str) -> bool:
    """专有标识符 = 含下划线（snake_case）或驼峰（camelCase），不是单个通用英文词。"""
    if "_" in name:
        return True
    return any(c.isupper() for c in name[1:])  # 首字母大写不算驼峰（如 "Status" 仍是通用词）


def mask_tokens(text: str, all_tables: set[str], all_columns: set[str],
                target_column: str | None = None) -> str:
    """把 text 里的业务标识符替换成类型占位符，返回掩码后的文本。

    all_tables / all_columns 是全 schema 的表/列名集合（不只当前表列），保证 evidence.query /
    root_cause 里出现的上游维表名也被掩码；target_column 是当前查询目标列，即使它是通用词也强制掩码。
    """
    tables = sorted((t for t in all_tables if t), key=len, reverse=True)
    columns = sorted((c for c in all_columns if c), key=len, reverse=True)

    # 1. 反引号包裹的标识符：`status` → target_col（或 target_table）
    def _repl_backtick(m: re.Match) -> str:
        ident = m.group(1)
        if ident in all_tables:
            return _TABLE_PLACEHOLDER
        if ident in all_columns:
            return _COLUMN_PLACEHOLDER
        return m.group(0)

    text = re.sub(r"`([^`]+)`", _repl_backtick, text)

    # 2. 表.列 限定形式：orders.status → target_table.target_col
    def _repl_qualified(m: re.Match) -> str:
        t, c = m.group(1), m.group(2)
        if t in all_tables:
            return f"{_TABLE_PLACEHOLDER}.{_COLUMN_PLACEHOLDER if c in all_columns else c}"
        return m.group(0)

    text = re.sub(r"\b(\w+)\.(\w+)\b", _repl_qualified, text)

    # 3. 表名（长词优先 + 词边界，防 "orders" 命中 "order_items" 前缀）
    for t in tables:
        text = re.sub(r"\b" + re.escape(t) + r"\b", _TABLE_PLACEHOLDER, text)

    # 4. 列名：仅「专有列名」或「当前目标列」掩码裸形式；通用词跳过
    for c in columns:
        if c in _COMMON_WORDS and c != target_column:
            continue
        if _is_proper(c) or c == target_column:
            text = re.sub(r"\b" + re.escape(c) + r"\b", _COLUMN_PLACEHOLDER, text)

    # 5. 日期：YYYY-MM-DD / YYYYMMDD
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", _DATE_PLACEHOLDER, text)
    text = re.sub(r"\b\d{8}\b", _DATE_PLACEHOLDER, text)

    # 6. 长数字 ID（≥10 位）
    text = re.sub(r"\b\d{10,}\b", _ID_PLACEHOLDER, text)

    return text
