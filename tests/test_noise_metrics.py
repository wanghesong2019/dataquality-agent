"""噪声消融分层指标（NPR/Oracle Recall/P@K 保留率/ΔMargin）的测试。"""
from dataquality_agent.eval.noise_metrics import (
    margin,
    noise_pruning_rate,
    oracle_recall,
    retention_rate,
)


def test_noise_pruning_rate():
    noise = {f"noise_{i}" for i in range(10)}
    candidates = {"noise_0", "real_1", "real_2"}  # 10 条噪声里残留 1 条
    assert noise_pruning_rate(noise, candidates) == 0.9
    assert noise_pruning_rate(set(), candidates) == 0.0  # 无噪声 → 0


def test_oracle_recall():
    cands = [{"real_1", "real_2"}, {"real_3"}, {"noise_9"}]
    rels = [{"real_1"}, {"real_3"}, {"real_3"}]  # 第3条 query 真相关被剪掉了
    assert oracle_recall(cands, rels) == 2 / 3


def test_retention_rate():
    assert abs(retention_rate(0.5, 0.6) - 0.833) < 1e-3
    assert retention_rate(0.5, 0.0) == 0.0  # 干净集为 0 → 防除零


def test_margin():
    assert margin(0.8, 0.3) == 0.5  # 真相关比噪声近 0.5
