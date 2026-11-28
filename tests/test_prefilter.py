"""层2 预过滤 prefilter 的测试：type/dynamics 硬过滤 + 血缘分级回退。"""
from dataquality_agent.rag.prefilter import prefilter
from dataquality_agent.rag.query import CaseQuery


class _Lin:
    def upstream(self, t):
        return {"dwd_a": ["ods_a"], "dwd_b": ["ods_b"]}.get(t, [])


def test_type_and_dynamics_are_hard_filters():
    cases = [
        {"id": "c1", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"},
        {"id": "c2", "type": "orphan", "table": "orders", "column": "order_id", "root_cause": "上游任务失败"},
    ]
    q = CaseQuery(anomaly_type="duplicate", table="orders", dynamics="snapshot")
    ids, tier = prefilter(cases, q, _Lin())
    assert ids == {"c1"}  # c2 因 type 不匹配被硬剔除


def test_lineage_tier_fallback_when_below_min():
    cases = [{"id": f"c{i}", "type": "duplicate", "table": f"t{i}", "column": "x", "root_cause": "脏数据注入"} for i in range(5)]
    q = CaseQuery(anomaly_type="duplicate", table="dwd_a", dynamics="snapshot")
    ids, tier = prefilter(cases, q, _Lin(), min_candidates=3)
    assert tier == "global_fallback" and len(ids) == 5  # 邻域/同层不足 → 全局


def test_lineage_neighbor_tier_recorded():
    cases = [{"id": "c1", "type": "duplicate", "table": "dwd_a", "column": "x", "root_cause": "脏数据注入"},
             {"id": "c2", "type": "duplicate", "table": "dwd_b", "column": "x", "root_cause": "脏数据注入"}]
    q = CaseQuery(anomaly_type="duplicate", table="dwd_a", dynamics="snapshot")
    ids, tier = prefilter(cases, q, _Lin(), min_candidates=1)
    assert tier == "lineage_neighbor" and ids == {"c1"}
