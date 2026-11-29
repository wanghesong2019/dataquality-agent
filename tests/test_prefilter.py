"""层2 预过滤 prefilter 的测试：type/dynamics 硬过滤 + 血缘分级回退。"""
from dataquality_agent.rag.embedder import BagOfWordsEmbedder
from dataquality_agent.rag.prefilter import prefilter
from dataquality_agent.rag.query import CaseQuery
from dataquality_agent.rag.retriever import Retriever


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


def test_index_preserves_dynamics_for_prefilter():
    """案例写入时固化的 dynamics 必须被 index 保留，否则 _case_dynamics 的固化分支不可达。"""
    r = Retriever(BagOfWordsEmbedder(["x"]))
    r.index([{"id": "c1", "text": "x", "type": "null_rate", "table": "t",
              "column": "c", "root_cause": "x", "dynamics": "cliff"}])
    q = CaseQuery(anomaly_type="null_rate", table="t", dynamics="cliff")
    ids, _ = prefilter(r.docs, q, _Lin())
    assert "c1" in ids  # 固化 dynamics="cliff" 应覆盖 type 默认的 snapshot


def test_prefilter_type_equality():
    """断言类型精确等价匹配（根因集合交集已废弃）：root_causes 列表被忽略，只按 type 全等。"""
    cases = [
        {"id": "c1", "type": "A", "table": "t1", "column": "x", "root_cause": "x"},
        {"id": "c2", "type": "A + B", "root_causes": ["A", "B"], "table": "t2", "column": "x", "root_cause": "x"},
        {"id": "c3", "type": "C", "table": "t3", "column": "x", "root_cause": "x"},
    ]
    q = CaseQuery(anomaly_type="A", table="t1", dynamics="snapshot")
    ids, _ = prefilter(cases, q, _Lin())
    assert ids == {"c1"}  # c2 虽 root_causes 含 "A"，但 type="A + B" ≠ "A"，不命中


def test_prefilter_no_type_match_tier():
    """无同 type 案例时返回空，tier 标记为 no_type_match（不跨 type 文本兜底）。"""
    cases = [{"id": "c1", "type": "duplicate", "table": "t1", "column": "x", "root_cause": "x"}]
    q = CaseQuery(anomaly_type="orphan", table="t1", dynamics="snapshot")
    ids, tier = prefilter(cases, q, _Lin())
    assert ids == set() and tier == "no_type_match"
