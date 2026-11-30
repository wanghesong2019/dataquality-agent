# 审批通过 → 克隆复检（recheck）设计

> 依据：demo 实机反馈——审批批完高危提案后没有「执行→验证」的下文，六拍闭环在审批处断掉。
> 定位：把「提出方案 → 人工批准 → 隔离环境验证 → 复检通过」的闭环补完整，让「离线克隆验证」这个核心卖点在 live demo 里真正落地。

## Intent & Why

当前 demo 的审批是「空转」：`hitl.py` 的 approve 节点只做 `interrupt → 记 Approval(decision) → 继续`，批的是「fix_sql 文本」本身，但「批准之后去执行、去验证」这一步不存在。较真的面试官一句「你批了，然后呢？谁执行？怎么验证？」正好打在这个断点上。

而文档（`docs/plans/2026-11-21-opensource-policies.md`）里写明的差异化卖点「离线克隆验证 + 审批门禁」，在 live 巡检里只有「审批门禁」半截，没有「克隆验证」这半截。

这一拍补上后半截：审批通过后，把 fix_sql 方案在**物理隔离的克隆库**上执行，重跑检测，看异常是否真的消除。

## Goals

1. 新增 `recheck` 图节点（插在 approve 之后、report 之前）：在克隆库上应用 fix_sql → 重跑检测 → 产出「每条异常是否消除」。
2. 复用现有 `clone_warehouse()`（`warehouse.py:318`）+ `run_detection()`（`detection/runner.py`），不重复造轮子。
3. 复检结果可观测（独立 span）、前端可展示。
4. 留 clone 升级接口（生产换 Postgres 时换克隆实现，节点代码零改动）。

## Non-goals / Anti-goals

- 不在生产库上执行（clone 是物理隔离，eval/harness 已证明这条路径安全）。
- 不验证 `ticket` 类方案（数据丢失类需上游重跑，克隆库上无法自动修；复检标记 `resolved=False` + 说明）。
- 本轮只做 DuckDB demo 克隆；Postgres 克隆实现后置，只留接口。

## Design

### 1. 新图节点 `recheck`

流程：`inspect → diagnose → remediate → approve → recheck → report`。

闭包注入 `clone_fn() -> WarehouseAdapter`（返回连到克隆库的 adapter）。节点逻辑：

1. 读 `state["remediations"]` + `state["approvals"]`，筛「要执行的方案」：
   `action_type == "fix_sql"` 且（`risk_level != "high"` 自动执行，或 `risk_level == "high"` 且 decision == "approved"）。
2. `adapter = clone_fn()` 拿到克隆库连接。
3. 逐条 fix_sql：`adapter.execute(sql)`，try/except 记 `applied`。
4. `run_detection(adapter)` 重跑检测 → 克隆库上的异常 `after`。
5. 对比：原 `state["anomalies"]` 每条按 `(type, table)` 是否还出现在 `after` → `resolved`。
6. 返回 `{"rechecks": [RecheckResult, ...]}`。

**复检基线**：克隆是同一份数据的副本（只差 applied 的 fix），`run_detection` 的默认基线（current_date=最新水位线、expected_schema=None）与初检一致，是 apples-to-apples 对比。

### 2. 数据模型 `RecheckResult`

```python
class RecheckResult(BaseModel):
    anomaly_type: str
    table: str
    action: str        # fix_sql / ticket
    risk_level: str    # low / medium / high
    decision: str      # auto / approved / rejected / pending
    applied: bool      # fix_sql 是否在克隆库执行成功
    resolved: bool     # 复检后该异常是否消失
```

### 3. clone 抽象（升级接口）

demo 装配：`clone_fn = lambda: DuckDBAdapter(duckdb.connect(clone_warehouse(settings.db_path, tmp_path)))`。
节点只依赖 `clone_fn() -> adapter`，不感知 DuckDB。生产接 Postgres → `clone_fn` 换成 `pg_dump/restore` 或 schema clone，节点零改动。这与 `DemoController` 的 `reset_fn/inject_fn` 闭包注入是同一套「组件化」手法。

### 4. 前端呈现（决策点 A）

**推荐 7 拍**：数仓 → 检测 → 归因 → 整改 → 审批 → **复检** → 可观测。

「复检」拍展示一张表：每条异常 → 方案 → 是否执行成功 → 复检后是否消除（绿=消除 / 红=残留 / 灰=ticket 不可自动验证）。叙事：审批通过后自动落到「复检」拍，看异常一条条变绿，把「隔离验证」具象化。

备选：并入「巡检报告」卡（保持 6 拍），在报告卡里加一行「复检 N 条已消除 · M 条残留」。

---

## What's left to the builder

- 后端：`RecheckResult` 模型；`make_recheck_node(clone_fn)` 节点；`graph.py` 加边 approve→recheck→report；`wiring.py` 装配 clone_fn。
- 前端：第 6 拍「复检」渲染（或并入报告卡）；审批后导航落到复检拍。
- 测试：recheck 节点单测（apply+复检口径，含 ticket 不可验证、apply 失败、无异常空态）。
