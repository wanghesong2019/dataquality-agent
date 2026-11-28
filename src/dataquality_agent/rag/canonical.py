"""层1 指纹归一化 / Canonical Case 折叠的接口（一期恒等实现）。

为什么只留接口：canonical 折叠把几十万条同构故障折叠成「标准故障模式 + 频次」，是规模层能力。
31 条 curated 案例上做折叠，索引规模没变化、还引入频次维护成本，是「为四层而四层」。
所以一期恒等返回，二期（规模层）按 (断言类型 + 异常形态 + 根因类别 + 修复 SQL AST 骨架) 归并。
"""


def canonical_key(case: dict) -> str:
    """标准故障模式签名。一期恒等返回 case["id"]；二期替换为折叠签名。"""
    return case["id"]


def fold_cases(cases: list[dict]) -> list[dict]:
    """把同构案例折叠成 CanonicalCase + frequency。一期恒等返回原序，不折叠。"""
    return cases
