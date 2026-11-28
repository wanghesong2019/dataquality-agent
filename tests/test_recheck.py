from dataquality_agent.models import Anomaly, Approval, Remediation


def _anomaly(type_, table):
    return Anomaly(type=type_, table=table)


def _state(anomalies, remediations, approvals=None):
    return {"anomalies": anomalies, "remediations": remediations, "approvals": approvals or []}


class _ExecAdapter:
    def __init__(self, fail=False):
        self.executed = []
        self.fail = fail

    def execute(self, sql, **kw):
        self.executed.append(sql)
        if self.fail:
            raise RuntimeError("boom")
        return []


def _patch_detection(monkeypatch, recheck_mod, after_anomalies):
    from dataquality_agent.detection.runner import DetectionReport
    monkeypatch.setattr(recheck_mod, "run_detection",
                        lambda adapter, **kw: DetectionReport(anomalies=after_anomalies))


def test_recheck_applies_fix_and_marks_resolved(monkeypatch):
    import dataquality_agent.agents.recheck as recheck_mod
    from dataquality_agent.agents.recheck import make_recheck_node

    adapter = _ExecAdapter()

    def fake_sandbox(tables):
        assert tables == {"orders"}
        return adapter

    _patch_detection(monkeypatch, recheck_mod, after_anomalies=[])

    node = make_recheck_node(fake_sandbox)
    result = node(_state(
        [_anomaly("duplicate", "orders")],
        [Remediation(action_type="fix_sql", sql_or_suggestion="DELETE FROM orders WHERE order_id IN (1,2)",
                     risk_level="low", reversibility="reversible")],
    ))
    r = result["rechecks"][0]
    assert adapter.executed == ["DELETE FROM orders WHERE order_id IN (1,2)"]
    assert r.applied is True
    assert r.resolved is True
    assert r.decision == "auto"
    assert r.reversibility == "reversible"


def test_recheck_skips_ticket(monkeypatch):
    import dataquality_agent.agents.recheck as recheck_mod
    from dataquality_agent.agents.recheck import make_recheck_node

    adapter = _ExecAdapter()
    _patch_detection(monkeypatch, recheck_mod,
                     after_anomalies=[_anomaly("orphan", "order_items")])  # 异常仍在

    node = make_recheck_node(lambda tables: adapter)
    result = node(_state(
        [_anomaly("orphan", "order_items")],
        [Remediation(action_type="ticket", sql_or_suggestion="上游重跑",
                     risk_level="low", reversibility="irreversible")],
    ))
    r = result["rechecks"][0]
    assert adapter.executed == []  # ticket 不执行
    assert r.applied is False
    assert r.resolved is False


def test_recheck_apply_failure_marks_unresolved(monkeypatch):
    import dataquality_agent.agents.recheck as recheck_mod
    from dataquality_agent.agents.recheck import make_recheck_node

    adapter = _ExecAdapter(fail=True)
    _patch_detection(monkeypatch, recheck_mod, after_anomalies=[_anomaly("duplicate", "orders")])

    node = make_recheck_node(lambda tables: adapter)
    result = node(_state(
        [_anomaly("duplicate", "orders")],
        [Remediation(action_type="fix_sql", sql_or_suggestion="DELETE FROM orders",
                     risk_level="high", reversibility="reversible")],
        approvals=[Approval(remediation_id="0", decision="approved")],
    ))
    r = result["rechecks"][0]
    assert r.applied is False
    assert r.resolved is False
    assert r.decision == "approved"


def test_recheck_only_applies_approved_high_risk(monkeypatch):
    import dataquality_agent.agents.recheck as recheck_mod
    from dataquality_agent.agents.recheck import make_recheck_node

    adapter = _ExecAdapter()
    _patch_detection(monkeypatch, recheck_mod, after_anomalies=[_anomaly("duplicate", "orders")])

    # 两条高危：第 0 条 approved、第 1 条 rejected
    node = make_recheck_node(lambda tables: adapter)
    result = node(_state(
        [_anomaly("duplicate", "orders"), _anomaly("duplicate", "sellers")],
        [Remediation(action_type="fix_sql", sql_or_suggestion="DELETE FROM orders", risk_level="high"),
         Remediation(action_type="fix_sql", sql_or_suggestion="DELETE FROM sellers", risk_level="high")],
        approvals=[Approval(remediation_id="0", decision="approved"),
                   Approval(remediation_id="1", decision="rejected")],
    ))
    assert adapter.executed == ["DELETE FROM orders"]  # 只执行 approved 那条
    assert result["rechecks"][0].decision == "approved"
    assert result["rechecks"][1].decision == "rejected"
    assert result["rechecks"][1].applied is False


def test_recheck_empty():
    from dataquality_agent.agents.recheck import make_recheck_node

    node = make_recheck_node(lambda tables: _ExecAdapter())
    result = node(_state([], []))
    assert result["rechecks"] == []


def test_recheck_l2_anomaly_unverifiable(monkeypatch):
    """recheck 不带 semantic_model 跑不了 L2，L2 异常不虚报「已消除」。"""
    import dataquality_agent.agents.recheck as recheck_mod
    from dataquality_agent.agents.recheck import make_recheck_node

    adapter = _ExecAdapter()
    _patch_detection(monkeypatch, recheck_mod, after_anomalies=[])  # recheck 只跑 L0/L1，after 无 L2

    node = make_recheck_node(lambda tables: adapter)
    result = node(_state(
        [Anomaly(type="semantic", table="dwd_orders", layer="l2")],
        [Remediation(action_type="ticket", sql_or_suggestion="", risk_level="low", reversibility="irreversible")],
    ))
    r = result["rechecks"][0]
    assert r.layer == "l2"
    assert r.resolved is False  # 不可自动验证，不虚报


def test_recheck_column_aware_resolved(monkeypatch):
    """同表同 type 不同列的异常，按 (type, table, column) 精确对比，不互相污染。"""
    import dataquality_agent.agents.recheck as recheck_mod
    from dataquality_agent.agents.recheck import make_recheck_node

    adapter = _ExecAdapter()
    _patch_detection(monkeypatch, recheck_mod, after_anomalies=[
        Anomaly(type="value_range", table="products", column="col2")])

    node = make_recheck_node(lambda tables: adapter)
    result = node(_state(
        [Anomaly(type="value_range", table="products", column="col1"),
         Anomaly(type="value_range", table="products", column="col2")],
        [Remediation(action_type="fix_sql", sql_or_suggestion="UPDATE products SET col1=0", risk_level="low"),
         Remediation(action_type="fix_sql", sql_or_suggestion="UPDATE products SET col2=0", risk_level="low")],
    ))
    assert result["rechecks"][0].resolved is True   # col1 已消除
    assert result["rechecks"][1].resolved is False  # col2 仍在
