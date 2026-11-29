"""合成噪声生成器 generate_noise_cases 的测试：难负样本不克隆正样本 + 合成血缘 Provider。"""
from dataquality_agent.rag.noise import generate_hard_negatives, generate_noise_cases


def test_surface_similar_never_identical_to_positive():
    pos = {"type": "duplicate", "table": "orders", "column": "order_id", "dynamics": "snapshot", "root_cause": "脏数据注入"}
    cases, _ = generate_noise_cases({"orders": ["order_id", "price"]}, n=50, mode="surface_similar")
    for c in cases:
        same = all(c.get(k) == pos[k] for k in ("type", "table", "column", "root_cause"))
        assert not (same and c.get("dynamics") == pos["dynamics"])  # 五元组不全同


def test_noise_scale_and_synthetic_lineage():
    cases, lin = generate_noise_cases({"orders": ["order_id"]}, n=100, mode="random")
    assert len(cases) == 100
    # 合成血缘 Provider 应能回答虚拟表 upstream
    assert hasattr(lin, "upstream")


class _NoopLin:
    def upstream(self, t):
        return []


def test_hard_negatives_same_table_diff_type():
    """同表异因：噪声与正样本同表但不同 type（验层2 type 硬过滤）。"""
    cases = [{"id": "c1", "type": "duplicate", "table": "orders", "column": "order_id",
              "root_cause": "脏数据注入", "dynamics": "snapshot"}]
    noise = generate_hard_negatives(cases, {}, _NoopLin(), 4, "same_table_diff_type")
    assert len(noise) == 4
    assert all(n["table"] == "orders" for n in noise)
    assert all(n["type"] != "duplicate" for n in noise)


def test_hard_negatives_same_type_cross_lineage():
    """同 type 跨血缘：噪声同 type 但表轮转（验层2 血缘回退把同表真样本排前）。"""
    cases = [
        {"id": "c1", "type": "duplicate", "table": "orders", "column": "order_id",
         "root_cause": "脏数据注入", "dynamics": "snapshot"},
        {"id": "c2", "type": "duplicate", "table": "payments", "column": "payment_id",
         "root_cause": "脏数据注入", "dynamics": "snapshot"},
    ]
    noise = generate_hard_negatives(cases, {}, _NoopLin(), 4, "same_type_cross_lineage")
    assert all(n["type"] == "duplicate" for n in noise)


def test_hard_negatives_same_type_diff_bucket():
    """同 type 同表同列、不同偏离分桶（验层3 bucket_probe 在文本层区分）。"""
    cases = [{"id": "c1", "type": "null_rate", "table": "orders", "column": "order_id",
              "root_cause": "r", "dynamics": "snapshot"}]
    noise = generate_hard_negatives(cases, {}, _NoopLin(), 4, "same_type_diff_bucket")
    assert all(n["type"] == "null_rate" and n["table"] == "orders" for n in noise)
    assert all("deviation_level" in (n.get("probe_features") or {}) for n in noise)
