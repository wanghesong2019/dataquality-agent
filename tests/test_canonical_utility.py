"""层1（canonical 折叠）与层4（效用/因果）接口 stub 的测试。"""
from dataquality_agent.rag.canonical import canonical_key, fold_cases, normalize_table
from dataquality_agent.rag.utility import case_utility, explains


def test_normalize_table_strips_date():
    assert normalize_table("orders_20261129") == "orders_<DATE>"
    assert normalize_table("orders") == "orders"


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


def test_explains_identity_true():
    assert explains({}, {}) is True
