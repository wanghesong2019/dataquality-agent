"""层4 因果一致性校验 + 修复效用加权的接口（一期无状态弱信号 / 恒等）。

case_utility 一期只读 case 写入时固化的 verified_resolved / rejected_count（沙箱复检 + 审批决策的
弱信号），二期自动执行落地后 case 写入侧追加 production_success_rate，这里直接读——保持无状态纯函数，
检索时不再传全量 recheck_history（低耦合）。

explains（因果反证）一期恒等返回 True（不反证）：历史案例 root_cause 能否物理解释当前 L1 探针证据
的规则映射依赖案例库长大，二期实现。
"""


def case_utility(case: dict) -> float:
    """效用分：resolved 过 +0.2、被驳回 -0.2、否则 0.0。无状态，读 case 固化的字段。"""
    if case.get("verified_resolved"):
        return 0.2
    if (case.get("rejected_count") or 0) > 0:
        return -0.2
    return 0.0


def explains(case: dict, probe_features: dict[str, str]) -> bool:
    """因果反证：一期恒等 True（不反证），二期按 root_cause → 预期证据规则映射实现。"""
    return True
