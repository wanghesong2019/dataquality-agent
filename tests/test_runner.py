from dataquality_agent.adapters import DuckDBAdapter
from dataquality_agent.data.injector import Injector
from dataquality_agent.detection.base import DETECTORS
from dataquality_agent.detection.runner import run_detection


def test_run_detection_clean(mini_warehouse):
    adapter = DuckDBAdapter(Injector(mini_warehouse).connect())
    report = run_detection(adapter)
    assert report.anomalies == []
    assert {"l0_rules", "l1_lineage", "l2_semantic"} <= set(report.stats)


def test_run_detection_detects_duplicate(mini_warehouse):
    inj = Injector(mini_warehouse)
    conn = inj.connect()
    adapter = DuckDBAdapter(conn)
    inj.run(conn, [{"type": "duplicate", "table": "orders", "key_cols": ["order_id"], "n": 1}])
    report = run_detection(adapter)
    assert "duplicate" in [a.type for a in report.anomalies]
    assert report.stats["l0_rules"] >= 0


def test_run_detection_detects_freshness(mini_warehouse):
    adapter = DuckDBAdapter(Injector(mini_warehouse).connect())
    report = run_detection(adapter, current_date="2018-01-05")
    assert "freshness" in [a.type for a in report.anomalies]


def test_run_detection_detects_schema_drift(mini_warehouse):
    inj = Injector(mini_warehouse)
    conn = inj.connect()
    adapter = DuckDBAdapter(conn)
    expected = {"dwd_orders": adapter.describe_table("dwd_orders")}
    inj.run(conn, [{"type": "schema_drift", "table": "dwd_orders", "drop_column": "order_approved_at"}])
    report = run_detection(adapter, expected_schema=expected)
    assert "schema_drift" in [a.type for a in report.anomalies]


def test_run_detection_isolates_detector_failure(mini_warehouse):
    """Review Focus #2：单个检测器抛异常不拖垮整次巡检，其它检测器照常跑。"""
    adapter = DuckDBAdapter(Injector(mini_warehouse).connect())

    class Boom:
        name = "boom"

        def detect(self, adapter, ctx):
            raise RuntimeError("boom")

    detectors = dict(DETECTORS)
    detectors["boom"] = Boom()
    report = run_detection(adapter, detectors=detectors)
    assert report.stats["boom"] == -1.0  # 失败被记录
    assert "l0_rules" in report.stats       # 其它检测器照常跑
    assert report.anomalies == []           # 干净数据不误报


def test_run_detection_non_olist_warehouse_graceful(tmp_path):
    """非 Olist 数仓（无 dwd_orders/daily_metrics）不崩溃：水位线缺表应空转，而非抛异常。"""
    adapter = DuckDBAdapter(tmp_path / "empty.duckdb")
    report = run_detection(adapter)
    assert report.anomalies == []


def test_anomalies_tagged_with_layer():
    from dataquality_agent.models import Anomaly, Evidence

    class _OneAnomaly:
        name = "l1_volume"

        def detect(self, adapter, ctx):
            return [Anomaly(type="volume", table="daily_metrics", evidence=Evidence(actual="x"))]

    class _Adapter:
        def list_tables(self):
            return []

        def execute(self, q):
            return []

    report = run_detection(_Adapter(), detectors={"l1_volume": _OneAnomaly()})
    assert [a.layer for a in report.anomalies] == ["l1"]


def test_run_detection_orders_layers():
    """三段调度：L0 检测器全在 L1 前、L1 全在 L2 前（按名前缀分桶，与注册顺序无关）。"""
    order = []

    class _D:
        def __init__(self, name):
            self.name = name

        def detect(self, adapter, ctx):
            order.append(self.name)
            return []

    class _A:
        def list_tables(self):
            return []

        def execute(self, q):
            return []

    detectors = {"l2_z": _D("l2_z"), "l1_b": _D("l1_b"), "l0_a": _D("l0_a"), "l1_c": _D("l1_c")}
    run_detection(_A(), detectors=detectors)
    assert [n.split("_")[0] for n in order] == ["l0", "l1", "l1", "l2"]


def test_run_detection_reports_table_missing_and_empty():
    """表可用性检查（L0 首位）：表不存在 → table_missing，空表 → empty_table，层标 l0。"""

    class _A:
        def __init__(self, counts):
            self.counts = counts  # {table: row_count | None(缺失)}

        def list_tables(self):
            return [t for t, n in self.counts.items() if n is not None]

        def describe_table(self, t):
            return ["c"] if self.counts.get(t) is not None else []

        def execute(self, q):
            import re
            m = re.search(r"FROM\s+(\w+)", q)
            t = m.group(1) if m else ""
            n = self.counts.get(t)
            return [[n]] if n is not None else []

    ad = _A({"orders": 100, "payments": None, "reviews": 0})
    report = run_detection(ad, detectors={})
    missing = {a.table for a in report.anomalies if a.type == "table_missing"}
    empty = {a.table for a in report.anomalies if a.type == "empty_table"}
    assert "payments" in missing
    assert "reviews" in empty
    assert all(a.layer == "l0" for a in report.anomalies)


def test_schema_drift_removed_marks_skip_l2():
    """schema_drift 高危（关键列 removed）→ 该表进 ctx.skip_l2_tables，阻断 L2。"""
    from dataquality_agent.detection.runner import _L1Schema

    ctx = {"expected_schema": {"orders": {"order_id": "str", "order_status": "str"}},
           "skip_l2_tables": set()}

    class _A:
        def describe_table(self, t):
            return {"order_id": "str"}  # 缺 order_status → removed

    anomalies = _L1Schema().detect(_A(), ctx)
    assert any(a.type == "schema_drift" for a in anomalies)
    assert ctx["skip_l2_tables"] == {"orders"}
