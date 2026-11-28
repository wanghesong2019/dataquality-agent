"""合成噪声生成器 generate_noise_cases 的测试：难负样本不克隆正样本 + 合成血缘 Provider。"""
from dataquality_agent.rag.noise import generate_noise_cases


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
