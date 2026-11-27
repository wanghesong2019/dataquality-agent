"""报告 Agent：汇总巡检结果。"""
from dataquality_agent.models import Report
from dataquality_agent.observability.tracing import trace_step
from dataquality_agent.prompts import build_report_prompt


def make_report_node(model):
    """返回报告节点函数。model 通过闭包注入。"""
    tracer = getattr(model, "tracer", None)

    @trace_step(tracer, "node:report")
    def report(state):
        n_anomalies = len(state.get("anomalies", []))
        n_remediations = len(state.get("remediations", []))
        try:
            summary = model(build_report_prompt(n_anomalies, n_remediations))
        except Exception:
            summary = f"{n_anomalies} anomalies, {n_remediations} remediation plans"
        return {"report": Report(
            summary=summary, anomaly_count=n_anomalies, remediation_count=n_remediations,
        )}
    return report
