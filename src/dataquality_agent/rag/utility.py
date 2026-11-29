"""层4 因果一致性校验 + 修复效用加权 + 检索后重排（确定性，不引入 LLM 重排）。

重排公式：
    final = RRF 分 × tier_weight(回退层级) × causal_factor(血缘因果) × (1 + case_utility)

- tier_weight：层2 回退层级作为置信度衰减（邻域 1.0 / 同层 0.85 / 全局 0.7），不再只记戳。
- causal_factor：候选案例的表与当前异常表无血缘连通时弱惩罚（0.6，不归零——血缘不连通≠一定
  不相关，保留跨业务线借鉴空间）；血缘异常优雅降级为不惩罚。
- case_utility：读案例固化字段（verified_resolved / rejected_count / verified_count）无状态加权，
  多次复现、验证已修复的案例排前。

均为纯函数，检索时不再传全量 recheck_history（低耦合）。
"""
import math


def _get(case, key, default):
    """兼容 dict 与 CaseHit（Pydantic model）两种取值。"""
    if isinstance(case, dict):
        return case.get(key, default)
    return getattr(case, key, default)


def case_utility(case) -> float:
    """效用分：resolved +0.2、复现频次 log 加权、被驳回 -0.2。

    time_decay 一期不做（案例库尚未可靠写入 timestamp，见 canonical.fold_cases），默认温和，
    留待 ingest 写入 timestamp 后补。
    """
    u = 0.0
    if _get(case, "verified_resolved", False):
        u += 0.2
    u += 0.1 * math.log(1 + max(0, _get(case, "verified_count", 0) or 0))
    if (_get(case, "rejected_count", 0) or 0) > 0:
        u -= 0.2
    return u


def _ancestors(lineage, table: str) -> set[str]:
    """DFS 收集 table 自身及全部上游祖先（防环）。血缘异常向上抛，由 causal_factor 捕获。"""
    seen: set[str] = set()
    stack = [table]
    while stack:
        t = stack.pop()
        if t in seen:
            continue
        seen.add(t)
        ups = lineage.upstream(t) or []
        stack.extend(ups)
    return seen


def causal_factor(case, query_table: str, lineage) -> float:
    """因果校验：case.table 是 query_table 自身或上游祖先 → 1.0；否则 0.6（弱惩罚，不归零）。"""
    case_table = _get(case, "table", "")
    if not case_table or not query_table:
        return 1.0
    try:
        connected = case_table in _ancestors(lineage, query_table)
    except Exception:
        return 1.0  # 血缘不可用 → 不惩罚
    return 1.0 if connected else 0.6


_TIER_WEIGHTS = {"lineage_neighbor": 1.0, "same_layer": 0.85, "global_fallback": 0.7}


def tier_weight(filtered_by: str) -> float:
    """层2 回退层级 → 置信度衰减因子（lineage_neighbor/same_layer/global_fallback/空）。"""
    return _TIER_WEIGHTS.get(filtered_by or "", 1.0)


def rerank(hits, q, lineage):
    """检索后重排：RRF 分 × tier_weight × causal_factor × (1 + utility)，按 final 降序返回。"""
    out = []
    for h in hits:
        final = (h.score * tier_weight(h.filtered_by) * causal_factor(h, q.table, lineage)
                 * (1 + case_utility(h)))
        out.append(h.model_copy(update={"score": final}))
    out.sort(key=lambda h: h.score, reverse=True)
    return out
