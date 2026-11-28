"""报告 Agent：汇总巡检结果。"""
from dataquality_agent.models import Report
from dataquality_agent.observability.tracing import trace_step
from dataquality_agent.prompts import build_report_prompt


def make_report_node(model):
    """返回报告节点函数。model 通过闭包注入。"""
    tracer = getattr(model, "tracer", None)

    @trace_step(tracer, "node:report")
    def report(state):
        anomalies = state.get("anomalies", [])
        remediations = state.get("remediations", [])
        n_anomalies = len(anomalies)
        n_remediations = len(remediations)
        n_high = sum(1 for r in remediations if getattr(r, "risk_level", "low") == "high")
        try:
            summary = model(build_report_prompt(n_anomalies, n_remediations, n_high)).strip()
        except Exception:
            summary = (
                f"本次巡检检出 {n_anomalies} 条异常，生成 {n_remediations} 条整改方案，"
                f"其中 {n_high} 条高危需人工审批。"
            )
        return {"report": Report(
            summary=summary, anomaly_count=n_anomalies, remediation_count=n_remediations,
        )}
    return report
