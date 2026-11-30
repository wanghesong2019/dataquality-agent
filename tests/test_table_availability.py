"""L0 首位表可用性检查（table_missing / empty_table + allow_empty）的测试。"""
from dataquality_agent.detection.rules import check_table_availability


class _Adapter:
    """最小 mock：present=存在的表，empty=空表。"""

    def __init__(self, present, empty=()):
        self.present = set(present)
        self.empty = set(empty)

    def describe_table(self, table):
        return ["c"] if table in self.present else []

    def execute(self, q):
        table = q.split("FROM")[-1].strip()
        if table in self.empty:
            return [[0]]
        if table in self.present:
            return [[100]]
        return [[0]]


def test_table_missing():
    ad = _Adapter(present={"orders"}, empty=())
    anomalies, fatal, empty = check_table_availability(ad, ["orders", "payments"])
    assert any(a.type == "table_missing" and a.table == "payments" for a in anomalies)
    assert fatal == {"payments"}
    assert empty == set()


def test_empty_table():
    ad = _Adapter(present={"orders", "payments"}, empty={"orders"})
    anomalies, fatal, empty = check_table_availability(ad, ["orders", "payments"])
    assert any(a.type == "empty_table" and a.table == "orders" for a in anomalies)
    assert fatal == set()
    assert empty == {"orders"}


def test_allow_empty_exempts():
    ad = _Adapter(present={"orders"}, empty={"orders"})
    anomalies, fatal, empty = check_table_availability(ad, ["orders"], allow_empty={"orders"})
    assert anomalies == [] and fatal == set() and empty == set()


def test_present_nonempty_no_anomaly():
    ad = _Adapter(present={"orders"}, empty=())
    anomalies, fatal, empty = check_table_availability(ad, ["orders"])
    assert anomalies == [] and fatal == set() and empty == set()


def test_describe_raises_is_missing():
    """describe_table 抛异常（权限/损坏）→ 视同表缺失，不 crash。"""

    class _BadAdapter(_Adapter):
        def describe_table(self, table):
            raise RuntimeError("boom")

    ad = _BadAdapter(present={"orders"}, empty=())
    anomalies, fatal, empty = check_table_availability(ad, ["orders"])
    assert any(a.type == "table_missing" for a in anomalies)
    assert fatal == {"orders"}
