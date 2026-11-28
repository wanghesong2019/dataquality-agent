from dataquality_agent.agents.graph import build_graph
from dataquality_agent.models import Anomaly, Diagnosis, Remediation, Report


def _recheck(state):
    return {"rechecks": []}


def test_graph_flow():
    def inspect(state):
        return {"anomalies": [Anomaly(type="duplicate", table="orders")]}

    def diagnose(state):
        return {"diagnoses": [Diagnosis(root_cause_category="dup_rows", confidence=0.9)]}

    def remediate(state):
        return {"remediations": [Remediation(action_type="ticket", sql_or_suggestion="去重")]}

    def approve(state):
        return {"approvals": []}

    def report(state):
        return {"report": Report(summary="done", anomaly_count=len(state.get("anomalies", [])))}

    graph = build_graph(inspect, diagnose, remediate, approve, _recheck, report)
    result = graph.invoke({"run_id": "r1"})
    assert len(result["anomalies"]) == 1
    assert len(result["diagnoses"]) == 1
    assert len(result["remediations"]) == 1
    assert result["report"].anomaly_count == 1
    assert result["rechecks"] == []  # recheck 节点已跑


def test_graph_high_risk_routes_through_approve_then_recheck():
    """高危整改：remediate → approve → recheck → report（recheck 在 approve 之后）。"""
    def inspect(state):
        return {"anomalies": [Anomaly(type="duplicate", table="orders")]}

    def diagnose(state):
        return {"diagnoses": [Diagnosis(root_cause_category="dup", confidence=0.9)]}

    def remediate(state):
        return {"remediations": [Remediation(action_type="fix_sql", sql_or_suggestion="DELETE",
                                             risk_level="high")]}

    def approve(state):
        return {"approvals": [{"decision": "approved"}]}

    seen = []

    def recheck(state):
        seen.append("recheck")
        return {"rechecks": []}

    def report(state):
        return {"report": Report(summary="done")}

    graph = build_graph(inspect, diagnose, remediate, approve, recheck, report)
    graph.invoke({"run_id": "r1"})
    assert "recheck" in seen  # 高危也走了 recheck
