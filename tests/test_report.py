from dataquality_agent.agents.report import make_report_node
from dataquality_agent.models import Anomaly, Remediation


def test_report_node():
    def fake_model(prompt):
        return "发现 2 个异常"

    node = make_report_node(fake_model)
    result = node({
        "anomalies": [Anomaly(type="dup", table="orders"), Anomaly(type="orphan", table="items")],
        "remediations": [Remediation(action_type="ticket", sql_or_suggestion="x")],
    })
    assert result["report"].anomaly_count == 2
    assert result["report"].remediation_count == 1
    assert result["report"].summary == "发现 2 个异常"


def test_report_node_chinese_fallback_with_high_risk():
    """LLM 失败时的兜底 summary 用中文，且带上高危数。"""
    def failing_model(prompt):
        raise RuntimeError("no llm")

    node = make_report_node(failing_model)
    result = node({
        "anomalies": [Anomaly(type="dup", table="orders")],
        "remediations": [Remediation(action_type="fix_sql", sql_or_suggestion="x", risk_level="high")],
    })
    assert result["report"].anomaly_count == 1
    assert result["report"].remediation_count == 1
    assert result["report"].summary == "本次巡检检出 1 条异常，生成 1 条整改方案，其中 1 条高危需人工审批。"


def test_report_node_passes_high_risk_to_prompt():
    from dataquality_agent.prompts import build_report_prompt
    captured = {}

    def fake_model(prompt):
        captured["prompt"] = prompt
        return "结论"

    node = make_report_node(fake_model)
    node({
        "anomalies": [Anomaly(type="dup", table="orders")],
        "remediations": [Remediation(action_type="fix_sql", sql_or_suggestion="x", risk_level="high")],
    })
    assert "1 条高危" in captured["prompt"]
    # 中文 prompt
    assert "1 条异常" in build_report_prompt(1, 1, 1)
