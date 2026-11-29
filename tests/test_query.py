"""结构化 CaseQuery / CaseHit + probe 分桶 + derive_dynamics 的测试。"""
from dataquality_agent.models import Anomaly
from dataquality_agent.rag.prefilter import derive_dynamics
from dataquality_agent.rag.query import CaseQuery, bucket_probe, build_query


def test_casequery_has_no_root_causes_field():
    """检索查询不得携带 root_causes（根因=不可观测的答案，属泄漏）；只允许可观测 anomaly_type。"""
    assert "root_causes" not in CaseQuery.model_fields
    q = CaseQuery(text="x", anomaly_type="duplicate")
    assert q.anomaly_type == "duplicate"


def test_bucket_probe_bins_deviation():
    assert bucket_probe(None) == ""
    assert bucket_probe(1.5) == "mild"
    assert bucket_probe(3.0) == "moderate"
    assert bucket_probe(6.0) == "extreme"


def test_derive_dynamics_by_layer():
    assert derive_dynamics(Anomaly(type="duplicate", table="orders", layer="l0")) == "snapshot"
    assert derive_dynamics(Anomaly(type="volume", table="daily_metrics", layer="l1")) == "cliff"
    assert derive_dynamics(Anomaly(type="x", table="t", layer="l2")) == "snapshot"


def test_build_query_from_anomaly():
    a = Anomaly(type="duplicate", table="orders", column="order_id", layer="l0",
                metric_value=3.0, expected_range="count<=1")
    q = build_query(a)
    assert q.anomaly_type == "duplicate" and q.table == "orders"
    assert q.column == "order_id" and q.dynamics == "snapshot"
    assert q.probe_features.get("deviation_level") == "moderate"


def test_build_query_text_omits_type():
    """type 已由层2 硬过滤，不重复编码进检索文本（候选集内 type 全同、无区分度）。"""
    a = Anomaly(type="duplicate", table="orders", column="order_id", layer="l0")
    q = build_query(a)
    assert "duplicate" not in q.text
    assert "orders" in q.text and "order_id" in q.text
