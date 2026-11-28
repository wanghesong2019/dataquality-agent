"""层2 预过滤（prefilter）+ 动力学形态派生（derive_dynamics）。

prefilter 在算相似度前用确定性规则砍搜索空间，返回 (candidate_ids, tier)：
1. 断言类型对齐（硬）：q.anomaly_type 命中 case.type 等价类（一期等价类 = 自身），不匹配即剔除。
2. 动力学形态对齐（硬）：q.dynamics == 案例侧 dynamics。
3. 血缘拓扑（分级回退）：邻域 → 同层前缀 → 全局，min_candidates 保底，返回实际生效 tier。

dynamics 与 anomaly_type 是两个正交维度（what 出了问题 vs how 出问题）。一期诚实边界：案例库不携带
layer/metric，案例侧 dynamics 只能由 type 近似（L1 时序类→cliff、其余→snapshot），与 type 过滤近乎冗余；
erosion（多窗口漂移）需检测层产多窗口基线，随 v0.4.0 声明式 L1 接入。所以 derive_dynamics 不是
type 查表（那会让两道硬过滤冗余成死代码），而是读 anomaly.layer。
"""

_LAYER_PREFIXES = ("ods_", "dwd_", "dws_", "ads_")

# L1 时序类异常（检测器名前缀 l1_*），单点 vs 基线偏离 → cliff
_CLIFF_TYPES = {"volume", "freshness", "distribution", "lineage_break", "schema_drift"}


def derive_dynamics(anomaly) -> str:
    """从异常所在的检测层派生动力学形态：l1（时序偏离）→ cliff，其余 → snapshot。"""
    return "cliff" if anomaly.layer == "l1" else "snapshot"


def _layer_of(table: str) -> str:
    """表名 → 数仓分层标签（ods/dwd/dws/ads）；无前缀默认 ods（Olist ODS 表不带前缀）。"""
    for p in _LAYER_PREFIXES:
        if table.startswith(p):
            return p.rstrip("_")
    return "ods"


def _case_dynamics(case: dict) -> str:
    """案例侧动力学形态：优先读 case 固化的 dynamics；缺省按 type 近似（一期临时）。"""
    if case.get("dynamics"):
        return case["dynamics"]
    return "cliff" if case.get("type", "") in _CLIFF_TYPES else "snapshot"


def _case_root_causes(case: dict) -> set[str]:
    """案例侧根因集合：优先读 root_causes 列表（多根因），否则退化单根因 type。"""
    rcs = case.get("root_causes")
    if rcs:
        return set(rcs)
    t = case.get("type", "")
    return {t} if t else set()


def _query_root_causes(q) -> set[str]:
    """查询侧根因集合：优先读 root_causes，否则退化单根因 anomaly_type。"""
    rcs = getattr(q, "root_causes", None)
    if rcs:
        return set(rcs)
    t = getattr(q, "anomaly_type", "")
    return {t} if t else set()


def _upstream(lineage, table: str) -> list[str]:
    try:
        return list(lineage.upstream(table) or [])
    except Exception:
        return []


def prefilter(cases, q, lineage, min_candidates=3):
    """两道硬过滤 + 血缘分级回退，返回 (candidate_ids, tier)。

    tier ∈ {type_hard(空), lineage_neighbor, same_layer, global_fallback}。
    """
    # 1. type（根因集合交集）+ dynamics 硬过滤
    q_rcs = _query_root_causes(q)
    hard = [
        c for c in cases
        if (q_rcs & _case_root_causes(c)) and _case_dynamics(c) == q.dynamics
    ]
    if not hard:
        return set(), "type_hard"

    # 2. 血缘分级回退：① 邻域（同表 + 上游/下游）② 同层 ③ 全局
    def _neighbor(c: dict) -> bool:
        t = c.get("table", "")
        if t == q.table:
            return True
        if t in _upstream(lineage, q.table):
            return True
        return q.table in _upstream(lineage, t)

    neighbor = [c for c in hard if _neighbor(c)]
    if len(neighbor) >= min_candidates:
        return {c["id"] for c in neighbor}, "lineage_neighbor"

    same_layer = [c for c in hard if _layer_of(c.get("table", "")) == _layer_of(q.table)]
    if len(same_layer) >= min_candidates:
        return {c["id"] for c in same_layer}, "same_layer"

    return {c["id"] for c in hard}, "global_fallback"
