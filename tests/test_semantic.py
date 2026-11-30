import json

import duckdb

from dataquality_agent.adapters import DuckDBAdapter
from dataquality_agent.detection.semantic import _column_profile, _parse_findings, run_semantic_checks


def _conn_with_dwd():
    conn = duckdb.connect()
    conn.execute("CREATE TABLE dwd_orders (order_id VARCHAR, order_purchase_timestamp TIMESTAMP, order_status VARCHAR)")
    conn.execute("CREATE TABLE dwd_order_items (order_id VARCHAR, price DOUBLE)")
    conn.execute("INSERT INTO dwd_orders VALUES ('o1', '2018-01-01 10:00:00', 'delivered')")
    conn.execute("INSERT INTO dwd_order_items VALUES ('o1', 10.0)")
    return conn


def _fake_model(findings):
    class FakeModel:
        def chat(self, messages, tools=None, tool_choice=None, response_format=None):
            return {"content": "", "tool_calls": [
                {"id": "1", "function": {"name": "submit_semantic_findings",
                                          "arguments": json.dumps({"findings": findings})}}
            ]}
    return FakeModel()


def test_semantic_returns_findings():
    adapter = DuckDBAdapter(_conn_with_dwd())
    model = _fake_model([{"column": "order_status", "evidence": "枚举值可疑"}])
    anomalies = run_semantic_checks(adapter, model)
    assert any(a.type == "semantic" and a.table == "dwd_orders" for a in anomalies)


def test_semantic_no_model_skips():
    assert run_semantic_checks(DuckDBAdapter(_conn_with_dwd()), None) == []


def test_column_profile_computes_fixed_size_metrics():
    """列画像：cardinality / null 率 / min-max / 示例值，固定大小（不随行数增长）。"""
    conn = _conn_with_dwd()
    conn.execute("INSERT INTO dwd_orders VALUES ('o1', '2018-01-02 10:00:00', 'delivered')")  # 重复 o1
    conn.execute("INSERT INTO dwd_orders VALUES ('o2', NULL, NULL)")  # null 行
    adapter = DuckDBAdapter(conn)
    profile = _column_profile(adapter, "dwd_orders", [("order_id", "VARCHAR"), ("order_status", "VARCHAR")])
    p = profile["order_id"]
    assert set(p) == {"type", "cardinality", "null_rate", "min", "max", "exemplars"}
    assert p["cardinality"] == 2  # o1, o2
    assert profile["order_status"]["null_rate"] == round(1 / 3, 4)  # 1 null / 3 rows


def _real_tool_call(name, arguments):
    return {"id": "call_abc123", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


def test_parse_findings_real_tool_call():
    resp = {"content": "", "tool_calls": [
        _real_tool_call("submit_semantic_findings",
                        {"findings": [{"column": "order_status", "evidence": "枚举可疑"}]})
    ]}
    assert _parse_findings(resp) == [{"column": "order_status", "evidence": "枚举可疑"}]


def test_parse_findings_empty_findings():
    resp = {"content": "", "tool_calls": [_real_tool_call("submit_semantic_findings", {"findings": []})]}
    assert _parse_findings(resp) == []


def test_parse_findings_picks_target_among_multiple_calls():
    resp = {"content": "", "tool_calls": [
        _real_tool_call("other_tool", {"x": 1}),
        _real_tool_call("submit_semantic_findings", {"findings": [{"column": "price", "evidence": "负值"}]}),
    ]}
    assert _parse_findings(resp) == [{"column": "price", "evidence": "负值"}]


def test_parse_findings_no_tool_calls():
    resp = {"content": "没发现问题", "tool_calls": []}
    assert _parse_findings(resp) == []


def test_parse_findings_missing_findings_key_defaults_empty():
    resp = {"content": "", "tool_calls": [_real_tool_call("submit_semantic_findings", {"other": 1})]}
    assert _parse_findings(resp) == []


def test_parse_findings_bad_json_degrades_empty():
    resp = {"content": "", "tool_calls": [
        {"id": "call_x", "type": "function",
         "function": {"name": "submit_semantic_findings", "arguments": "not json"}}
    ]}
    assert _parse_findings(resp) == []


def test_semantic_bad_json_degrades_to_empty():
    class BadModel:
        def chat(self, messages, tools=None, tool_choice=None, response_format=None):
            return {"content": "", "tool_calls": [
                {"id": "1", "function": {"name": "submit_semantic_findings", "arguments": "not json"}}
            ]}

    assert run_semantic_checks(DuckDBAdapter(_conn_with_dwd()), BadModel()) == []


def test_semantic_filters_low_confidence():
    adapter = DuckDBAdapter(_conn_with_dwd())
    model = _fake_model([
        {"column": "order_status", "evidence": "low confidence", "confidence": 0.5},
        {"column": "price", "evidence": "high confidence", "confidence": 0.9},
    ])
    anomalies = run_semantic_checks(adapter, model)
    cols = [a.column for a in anomalies if a.type == "semantic"]
    assert "price" in cols
    assert "order_status" not in cols


def test_l2_skips_tables_without_llm_call():
    """skip_tables 里的表不调 describe_table、也不调 LLM（空表/fatal/skip_l2 短路）。"""
    calls = []

    class _Model:
        def chat(self, messages, tools=None, tool_choice=None):
            calls.append(1)
            return {}

    class _A:
        def describe_table(self, t):
            raise AssertionError("skip 时不应 describe_table")

    out = run_semantic_checks(_A(), _Model(), tables=["dwd_orders"], skip_tables={"dwd_orders"})
    assert out == [] and calls == []
