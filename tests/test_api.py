import sqlite3
import time

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver

from dataquality_agent.agents.graph import build_graph
from dataquality_agent.agents.hitl import make_approve_node
from dataquality_agent.api.main import create_app
from dataquality_agent.api.runtime import PatrolRuntime, RunStore
from dataquality_agent.models import Anomaly, Diagnosis, Remediation, Report


def _mock_graph(high_risk=True, checkpointer=None):
    def inspect(state):
        return {"anomalies": [Anomaly(type="orphan", table="order_items")]}

    def diagnose(state):
        return {"diagnoses": [Diagnosis(root_cause_category="上游任务失败", confidence=0.9)]}

    def remediate(state):
        risk = "high" if high_risk else "low"
        return {"remediations": [Remediation(action_type="fix_sql", sql_or_suggestion="DELETE", risk_level=risk)]}

    def recheck(state):
        return {"rechecks": []}

    def report(state):
        return {"report": Report(summary="done")}

    return build_graph(inspect, diagnose, remediate, make_approve_node(), recheck, report,
                       checkpointer=checkpointer or MemorySaver())


def _persistent_graph(checkpoint_path):
    return _mock_graph(high_risk=True, checkpointer=SqliteSaver(sqlite3.connect(checkpoint_path, check_same_thread=False)))


def test_patrol_awaiting_approval_and_resume():
    runtime = PatrolRuntime(_mock_graph(high_risk=True))
    client = TestClient(create_app(runtime))

    # 触发巡检 → 异步 running → 轮询到高危审批点
    resp = client.post("/patrol")
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    assert resp.json()["status"] == "running"
    _wait_status(client, run_id, "awaiting_approval")

    # 审批通过 → 恢复 → 完成
    resp = client.post(f"/patrol/{run_id}/approve", json={"decision": {"0": "approved"}})
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"

    # 查询结果
    resp = client.get(f"/patrol/{run_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"
    assert resp.json()["state"]["report"]["summary"] == "done"


def test_patrol_completes_without_approval():
    runtime = PatrolRuntime(_mock_graph(high_risk=False))
    client = TestClient(create_app(runtime))
    resp = client.post("/patrol")
    run_id = resp.json()["run_id"]
    assert resp.json()["status"] == "running"
    _wait_status(client, run_id, "completed")


def test_patrol_unknown_run_id_404():
    client = TestClient(create_app(PatrolRuntime(_mock_graph())))
    resp = client.get("/patrol/nonexistent")
    assert resp.status_code == 404


def test_static_frontend_served(tmp_path):
    (tmp_path / "index.html").write_text("<html>dashboard</html>", encoding="utf-8")
    client = TestClient(create_app(PatrolRuntime(_mock_graph()), static_dir=str(tmp_path)))
    resp = client.get("/")
    assert resp.status_code == 200
    assert "dashboard" in resp.text


def test_restart_recovery(tmp_path):
    """进程重启后（同一 checkpoint 文件 + RunStore），list_runs 仍能列出、approve 仍能恢复。"""
    cp = str(tmp_path / "cp.sqlite")
    store = str(tmp_path / "runs.sqlite")

    r1 = PatrolRuntime(_persistent_graph(cp), RunStore(store))
    r1.trigger("abc")
    _wait_runtime_status(r1, "abc", "awaiting_approval")  # 等后台线程跑到审批点

    # 模拟重启：新 runtime 实例，同一 checkpoint + RunStore 文件
    r2 = PatrolRuntime(_persistent_graph(cp), RunStore(store))
    assert "abc" in r2.list_runs()
    r2.approve("abc", {"0": "approved"})
    assert r2.get("abc")["status"] == "completed"


def test_restart_get_restores_state(tmp_path):
    """重启后直接 GET 历史 run（不先 approve），state 从 checkpointer 恢复而非内存缓存。"""
    cp = str(tmp_path / "cp.sqlite")
    store = str(tmp_path / "runs.sqlite")

    r1 = PatrolRuntime(_persistent_graph(cp), RunStore(store))
    r1.trigger("abc")
    _wait_runtime_status(r1, "abc", "awaiting_approval")  # 等后台线程跑到审批点

    # 模拟重启：新实例无内存缓存，get 走 run_store + checkpointer 恢复分支
    r2 = PatrolRuntime(_persistent_graph(cp), RunStore(store))
    got = r2.get("abc")
    assert got["status"] == "awaiting_approval"
    assert got["state"]["anomalies"][0]["type"] == "orphan"


def test_runstore_empty(tmp_path):
    """空 RunStore（Review Focus #3）：list_ids 为空、load 未知 run 返回 None。"""
    store = RunStore(str(tmp_path / "runs.sqlite"))
    assert store.list_ids() == []
    assert store.load("nope") is None


def test_runstore_concurrent_writes(tmp_path):
    """多线程并发 save 不应抛 sqlite locked（RunStore 加锁串行化）。"""
    import threading
    store = RunStore(str(tmp_path / "runs.sqlite"))
    errors = []

    def save(i):
        try:
            store.save(f"run-{i}", "completed")
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=save, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(store.list_ids()) == 20


def test_get_returns_trace_and_cost():
    from dataquality_agent.observability.tracing import Tracer
    from dataquality_agent.models import CostLedger
    rt = PatrolRuntime(_mock_graph(high_risk=False), tracer=Tracer(), cost_ledger=CostLedger())
    rid = rt.trigger()["run_id"]
    got = rt.get(rid)
    assert "trace" in got and isinstance(got["trace"], list)
    assert "cost" in got and "total_tokens" in got["cost"]


def test_demo_reset_and_inject_endpoints():
    from dataquality_agent.api.demo import DemoController
    calls = []

    def _reset():
        calls.append("reset")

    def _inject():
        calls.append("inject")
        return {"injected": 5, "faults": [{"type": "duplicate", "table": "orders", "rows": 3, "desc": "d"}]}

    demo = DemoController(reset_fn=_reset, inject_fn=_inject)
    client = TestClient(create_app(PatrolRuntime(_mock_graph()), demo=demo))
    assert client.post("/demo/reset").json() == {"status": "reset"}
    assert client.post("/demo/inject").json() == {
        "status": "injected",
        "injected": 5,
        "faults": [{"type": "duplicate", "table": "orders", "rows": 3, "desc": "d"}],
    }
    assert calls == ["reset", "inject"]


def test_fault_summary_resolves_table():
    """orphan 用 child_table、普通类型用 table；rows=n、desc 透传。"""
    from dataquality_agent.api.demo import fault_summary
    orphan = {"type": "orphan", "child_table": "order_items", "parent_table": "products",
              "parent_pk": "product_id", "child_fk": "product_id", "n": 20, "desc": "d"}
    assert fault_summary(orphan) == {"type": "orphan", "table": "order_items", "rows": 20, "desc": "d"}
    fanout = {"type": "join_fanout", "table": "sellers", "key_cols": ["seller_id"], "n": 2, "desc": "d"}
    assert fault_summary(fanout) == {"type": "join_fanout", "table": "sellers", "rows": 2, "desc": "d"}


def test_demo_specs_have_desc_and_summarize():
    """5 类 DEMO_SPECS 每条都有 desc，且 fault_summary 产出 {type,table,rows,desc}。"""
    from dataquality_agent.api.demo import DEMO_SPECS, fault_summary
    assert len(DEMO_SPECS) == 5
    for s in DEMO_SPECS:
        assert "desc" in s
        assert set(fault_summary(s)) == {"type", "table", "rows", "desc"}


def _wait_status(client, run_id, target, timeout=5.0):
    """轮询 client GET /patrol/{run_id} 直到 status == target。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get(f"/patrol/{run_id}").json()
        if last["status"] == target:
            return last
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} 未在 {timeout}s 内到达 {target}，最后状态 {last}")


def _wait_runtime_status(runtime, run_id, target, timeout=5.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = runtime.get(run_id)
        if last["status"] == target:
            return last
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} 未在 {timeout}s 内到达 {target}，最后状态 {last}")


def test_trigger_async_returns_running_then_completes():
    """异步触发：trigger 立即返回 running，图在后台线程跑（慢 inspect 阻塞证明异步）。"""

    def slow_inspect(state):
        time.sleep(0.3)
        return {"anomalies": [Anomaly(type="orphan", table="order_items")]}

    def diagnose(state):
        return {"diagnoses": [Diagnosis(root_cause_category="upstream task failure", confidence=0.9)]}

    def remediate(state):
        return {"remediations": [Remediation(action_type="fix_sql", sql_or_suggestion="DELETE", risk_level="low")]}

    def recheck(state):
        return {"rechecks": []}

    def report(state):
        return {"report": Report(summary="done")}

    graph = build_graph(slow_inspect, diagnose, remediate, make_approve_node(), recheck, report,
                        checkpointer=MemorySaver())
    rt = PatrolRuntime(graph)
    rid = rt.trigger()["run_id"]
    assert rt.get(rid)["status"] == "running"  # 立即返回，图在后台
    _wait_runtime_status(rt, rid, "completed")


def test_warehouse_overview_layering():
    from dataquality_agent.api.warehouse import build_warehouse_overview

    class _A:
        def list_tables(self):
            return ["orders", "dwd_orders", "dim_date", "daily_metrics", "ads_order_wide"]

        def row_count(self, t):
            return 10

    ov = build_warehouse_overview(_A())
    assert ov["layers"]["ods"] == ["orders"]
    assert ov["layers"]["dwd"] == ["dwd_orders"]
    assert ov["layers"]["dim"] == ["dim_date"]
    assert ov["layers"]["dws"] == ["daily_metrics"]
    assert ov["layers"]["ads"] == ["ads_order_wide"]
    assert ("orders", "dwd_orders") in ov["edges"]


def test_trigger_failure_sets_failed_status():
    """图中途抛异常（如 LLM 无 key）→ 状态应落为 failed + 带 error，而不是永远 running。"""

    def crash(state):
        raise RuntimeError("boom")

    graph = build_graph(crash, crash, crash, make_approve_node(), crash, crash, checkpointer=MemorySaver())
    rt = PatrolRuntime(graph)
    rid = rt.trigger()["run_id"]
    _wait_runtime_status(rt, rid, "failed")
    got = rt.get(rid)
    assert got["status"] == "failed"
    assert "error" in got and "boom" in got["error"]


def test_trace_reset_per_trigger():
    from dataquality_agent.models import CostLedger
    from dataquality_agent.observability.tracing import Tracer
    t = Tracer()
    t.start_span("stale")  # 上一轮残留 span
    rt = PatrolRuntime(_mock_graph(high_risk=False), tracer=t, cost_ledger=CostLedger())
    rid = rt.trigger()["run_id"]
    _wait_runtime_status(rt, rid, "completed")
    assert rt.get(rid)["trace"] == []  # 新一轮 trigger 后 trace 不再累积上一轮


def test_health_llm_configured(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    client = TestClient(create_app(PatrolRuntime(_mock_graph())))
    assert client.get("/health").json()["llm_configured"] is False
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    assert client.get("/health").json()["llm_configured"] is True


def test_warehouse_overview_uses_custom_lineage():
    from dataquality_agent.api.warehouse import build_warehouse_overview

    class _A:
        def list_tables(self):
            return ["a", "b"]

        def row_count(self, t):
            return 1

    class _L:
        def all_edges(self):
            return [("b", "a")]

    ov = build_warehouse_overview(_A(), lineage=_L())
    assert ov["edges"] == [("b", "a")]
