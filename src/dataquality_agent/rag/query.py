"""结构化检索 Query（CaseQuery）与命中结果（CaseHit）+ probe 特征分桶 + 从 Anomaly 构造。

为什么需要 CaseQuery：之前检索只收一个裸文本 string（f"{type} {table} {column}"，见
agents/diagnose.py 的 assemble_evidence），把检测层已产出的结构化信号（metric_value /
expected_range / 检测层）全丢了。CaseQuery 把这些信号作为「确定性构造」的一等字段带进检索，
配合层2 预过滤（type/dynamics）与层3 掩码，让检索对齐「症状机制」而非「业务名词」。

probe_features 分桶（bucket_probe）：连续数值（如膨胀倍数 3.0x）直接进 BM25 词项会对不上
（历史 "2.8x" vs 当前 "3.2x" 完全失配），先语义分桶成 mild/moderate/extreme 才能稳定匹配。
"""
import re

from pydantic import BaseModel, Field

from dataquality_agent.rag.prefilter import derive_dynamics


class CaseQuery(BaseModel):
    """结构化检索查询：自由文本 + 断言类型/表/列 + 确定性探针特征 + 动力学形态。"""

    text: str = ""                          # 自由文本（LLM 写 / fallback 拼装）
    anomaly_type: str = ""                  # 断言类型，硬约束（duplicate/orphan/null_rate/...）
    table: str = ""
    column: str | None = None
    probe_features: dict[str, str] = Field(default_factory=dict)  # 已分桶的确定性探针特征
    dynamics: str = ""                      # cliff / erosion / snapshot


class CaseHit(BaseModel):
    """检索命中：案例可读字段 + 融合分 + 实际生效的过滤层级 + 层4 效用字段。"""

    id: str
    text: str
    type: str = ""
    root_cause: str = ""
    table: str = ""
    column: str | None = None
    score: float = 0.0
    filtered_by: str = ""   # no_type_match / lineage_neighbor / same_layer / global_fallback / ""
    # 层4 效用重排所需（读案例固化字段；CaseHit 携带供 rerank 用）
    verified_count: int = 0
    verified_resolved: bool = False
    rejected_count: int = 0


def bucket_probe(value: float | str | None) -> str:
    """把偏离倍数语义分桶成 mild(<2x)/moderate(2~5x)/extreme(>5x)；None/不可解析返回空串。"""
    if value is None:
        return ""
    if isinstance(value, str):
        m = re.search(r"\d+(?:\.\d+)?", value)
        if m is None:
            return ""
        x = float(m.group())
    else:
        try:
            x = float(value)
        except (TypeError, ValueError):
            return ""
    if x < 2:
        return "mild"
    if x <= 5:
        return "moderate"
    return "extreme"


def build_query(anomaly, text: str = "") -> CaseQuery:
    """从 Anomaly 确定性构造 CaseQuery（不靠 LLM）。

    分桶后的 probe 特征既存进 probe_features（结构化），也拼进 text（BM25/embedder 捕获）——
    见 plan 的 scope ruling：一期不做 text/probe 两字段独立 RRF 多路。

    注意：text 不重复编码 anomaly.type——层2 已按 type 硬过滤，候选集内 type 全同、无区分度
    （层间边界：层2=离散硬约束，层3=软语义/连续特征）。
    """
    deviation = bucket_probe(anomaly.metric_value)
    probe: dict[str, str] = {}
    if deviation:
        probe["deviation_level"] = deviation
    base = text or f"{anomaly.table} {anomaly.column or ''}".strip()
    if deviation:
        base = f"{base} deviation_level={deviation}"
    return CaseQuery(
        text=base,
        anomaly_type=anomaly.type,
        table=anomaly.table,
        column=anomaly.column,
        probe_features=probe,
        dynamics=derive_dynamics(anomaly),
    )
