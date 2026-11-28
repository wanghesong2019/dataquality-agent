"""复检节点：审批后，在隔离沙箱执行 fix_sql → 重跑检测 → 每条异常标 resolved。

「沙箱复检」是「离线克隆验证」的 live 落地：修复方案先在隔离环境执行、验证真的能消除异常，
不碰生产库。sandbox_fn(tables) 闭包注入——demo = DuckDB 全仓克隆（太小无所谓），生产 =
Iceberg 快照 / temp schema / 分区部分抽取（接口的 tables 参数就是为 partial 预留的）。

复检口径：只对比「原异常 (type, table) 在修复后是否还检出」，不关心修复后是否冒出新异常
（那是更进一步的回归检测，后置）。
"""
from dataquality_agent.detection.runner import run_detection
from dataquality_agent.models import RecheckResult
from dataquality_agent.observability.tracing import trace_step


def make_recheck_node(sandbox_fn, tracer=None):
    """返回复检节点函数。sandbox_fn(tables: set[str]) -> WarehouseAdapter 通过闭包注入。

    - 筛要执行的方案：action_type == fix_sql 且（低/中危自动，或高危 decision == approved）。
    - approve 节点的 remediation_id 是 pending 下标（非原 remediation 下标），这里重排高危序映射回。
    - run_detection 不带 semantic_model（L2 跳过），复检只跑确定性 L0/L1（demo 故障全是 L0）。
    """
    @trace_step(tracer, "node:recheck")
    def recheck(state):
        anomalies = state.get("anomalies", [])
        remediations = state.get("remediations", [])
        approvals = state.get("approvals", [])
        if not anomalies:
            return {"rechecks": []}  # 无异常：无需克隆/复检

        # 重排高危序：approve 里 pending = [高危 remediation]，approvals[k] 对应 pending[k]
        high_indices = [i for i, r in enumerate(remediations) if r.requires_approval]
        decision = {}
        for k, ap in enumerate(approvals):
            if k < len(high_indices):
                decision[high_indices[k]] = (ap.decision or "pending")

        # 筛要执行的 fix_sql
        to_apply = {}
        for i, r in enumerate(remediations):
            if r.action_type != "fix_sql":
                continue
            if r.risk_level == "high":
                if decision.get(i) == "approved":
                    to_apply[i] = r
            else:
                to_apply[i] = r

        tables = {a.table for a in anomalies}
        adapter = sandbox_fn(tables)

        applied = {}
        for i, r in to_apply.items():
            try:
                adapter.execute(r.sql_or_suggestion)
                applied[i] = True
            except Exception:
                applied[i] = False

        after = run_detection(adapter).anomalies
        after_keys = {(a.type, a.table, a.column or "") for a in after}

        rechecks = []
        for i, a in enumerate(anomalies):
            r = remediations[i] if i < len(remediations) else None
            # L2 语义异常 recheck 不带 semantic_model 跑不了，不虚报「已消除」；
            # L0/L1 按 (type, table, column) 精确对比
            verifiable = a.layer != "l2"
            resolved = ((a.type, a.table, a.column or "") not in after_keys) if verifiable else False
            rechecks.append(RecheckResult(
                anomaly_type=a.type,
                table=a.table,
                column=a.column,
                layer=a.layer,
                action=r.action_type if r else "none",
                risk_level=r.risk_level if r else "low",
                reversibility=r.reversibility if r else "unknown",
                decision=decision.get(i, "auto"),
                applied=applied.get(i, False),
                resolved=resolved,
            ))
        return {"rechecks": rechecks}
    return recheck
