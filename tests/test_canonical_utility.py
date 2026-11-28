"""层1（canonical 折叠）与层4（效用/因果）接口 stub 的测试。"""
from dataquality_agent.rag.canonical import canonical_key, fold_cases
from dataquality_agent.rag.utility import case_utility, explains


def test_fold_cases_identity():
    cases = [{"id": "a"}, {"id": "b"}]
    assert fold_cases(cases) == cases and canonical_key(cases[0]) == "a"


def test_case_utility_reads_baked_fields():
    assert case_utility({"verified_resolved": True, "rejected_count": 0}) == 0.2
    assert case_utility({"verified_resolved": False, "rejected_count": 3}) == -0.2
    assert case_utility({}) == 0.0


def test_explains_identity_true():
    assert explains({}, {}) is True
