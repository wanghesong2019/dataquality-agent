"""层1（canonical 折叠）与层4（效用/因果/重排）的测试。"""
from dataquality_agent.rag.canonical import canonical_key, fold_cases, normalize_table
from dataquality_agent.rag.query import CaseHit, CaseQuery
from dataquality_agent.rag.utility import case_utility, causal_factor, rerank, tier_weight


def test_normalize_table_strips_date():
    assert normalize_table("orders_20261129") == "orders_<DATE>"
    assert normalize_table("orders") == "orders"


def test_normalize_table_year_and_month_partitions():
    """年份/年月分区归 <DATE>，短数字后缀归 <RUN>，日期+运行后缀整体归 <DATE>。"""
    assert normalize_table("ods_2024") == "ods_<DATE>"        # 年份分区，不是运行批次
    assert normalize_table("fact_202401") == "fact_<DATE>"    # 年月分区
    assert normalize_table("orders_42") == "orders_<RUN>"     # 短序号/运行批次
    assert normalize_table("orders_0") == "orders_<RUN>"
    assert normalize_table("dwd_orders_20261129_0") == "dwd_orders_<DATE>"  # 日期+运行后缀


def test_fold_collapses_same_signature():
    """同签名（含规范化表名）的近重复案例折叠成 1 条，verified_count 累计。"""
    cases = [
        {"id": "a1", "type": "null_rate", "table": "orders_20261129", "column": "order_id",
         "dynamics": "cliff", "root_cause": "上游任务失败", "text": "x"},
        {"id": "a2", "type": "null_rate", "table": "orders_20261130", "column": "order_id",
         "dynamics": "cliff", "root_cause": "上游任务失败", "text": "y"},
    ]
    folded = fold_cases(cases)
    assert len(folded) == 1
    assert folded[0]["verified_count"] == 2


def test_fold_keeps_different_root_cause():
    """同症状不同根因（root_cause 进签名）不合并覆盖。"""
    cases = [
        {"id": "a", "type": "null_rate", "table": "orders", "column": "order_id",
         "dynamics": "cliff", "root_cause": "上游OOM", "text": "x"},
        {"id": "b", "type": "null_rate", "table": "orders", "column": "order_id",
         "dynamics": "cliff", "root_cause": "字段类型变更", "text": "y"},
    ]
    folded = fold_cases(cases)
    assert len(folded) == 2


def test_fold_skips_no_table():
    """缺结构化定位字段（table 为空）的纯文本样本跳过折叠，不因空字段坍缩。"""
    cases = [
        {"id": "a", "type": "x", "root_cause": "r", "text": "t1"},
        {"id": "b", "type": "x", "root_cause": "r", "text": "t2"},
    ]
    folded = fold_cases(cases)
    assert len(folded) == 2


def test_case_utility_reads_baked_fields():
    assert case_utility({"verified_resolved": True, "rejected_count": 0}) == 0.2
    assert case_utility({"verified_resolved": False, "rejected_count": 3}) == -0.2
    assert case_utility({}) == 0.0


def test_case_utility_counts_verified():
    """verified_count（层1 折叠频次）进效用分：复现越多的案例效用越高。"""
    assert case_utility({"verified_count": 5}) > case_utility({"verified_count": 0})


def test_case_utility_nonnegative_verified_count():
    """负 verified_count（脏数据）不 crash，防御 max(0, ...)。"""
    assert case_utility({"verified_count": -1}) == 0.0


class _Lin:
    def upstream(self, t):
        return {"dwd_a": ["ods_a"]}.get(t, [])


class _BadLin:
    def upstream(self, t):
        raise RuntimeError("boom")


def test_causal_factor_upstream_is_one():
    assert causal_factor({"table": "ods_a"}, "dwd_a", _Lin()) == 1.0   # 上游祖先
    assert causal_factor({"table": "dwd_a"}, "dwd_a", _Lin()) == 1.0   # 同表


def test_causal_factor_unrelated_is_penalized():
    assert causal_factor({"table": "orders"}, "dwd_a", _Lin()) == 0.6  # 血缘不连通 → 弱惩罚


def test_causal_factor_lineage_error_graceful():
    assert causal_factor({"table": "orders"}, "dwd_a", _BadLin()) == 1.0  # 血缘异常 → 不惩罚、不 crash


def test_tier_weight_map():
    assert tier_weight("lineage_neighbor") == 1.0
    assert tier_weight("same_layer") == 0.85
    assert tier_weight("global_fallback") == 0.7
    assert tier_weight("") == 1.0


def test_rerank_bumps_verified_resolved():
    """verified_resolved 案例重排后靠前（效用加权，而非只看原始 RRF 分）。"""
    hits = [
        CaseHit(id="a", text="x", table="orders", score=0.5, filtered_by="lineage_neighbor"),
        CaseHit(id="b", text="y", table="orders", score=0.6, filtered_by="lineage_neighbor",
                verified_resolved=True),
    ]
    reranked = rerank(hits, CaseQuery(table="orders"), _Lin())
    assert reranked[0].id == "b"
