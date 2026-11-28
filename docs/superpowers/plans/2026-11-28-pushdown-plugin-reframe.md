# 可回滚分级 + 沙箱复检 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (Native) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地「可回滚分级框架」+「沙箱复检」：整改方案加 `reversibility` 确定性分级；新增 `recheck` 节点（审批后在隔离沙箱执行 fix_sql → 重跑检测 → 每条异常标 `resolved`）；前端第 7 拍「复检」。

**Architecture:** 后端在 `Remediation` 加 `reversibility`（确定性规则判定，不靠 LLM）；新增 `agents/recheck.py` 的 `make_recheck_node(sandbox_fn)`，`sandbox_fn(tables)` 闭包注入（demo=DuckDB 全仓克隆，接口留 partial）；`graph.py` 加边 approve→recheck→report；前端加第 7 拍。

**Tech Stack:** Python + LangGraph + DuckDB + 纯静态 HTML/CSS/JS。

**Spec:** `docs/superpowers/specs/2026-11-28-pushdown-plugin-reframe-design.md`

## Global Constraints

- `reversibility` 确定性规则判定，不靠 LLM（对齐 deterministic-first）。
- `sandbox_fn(tables)` 接口留 partial 抽取；demo 实现全仓克隆（DuckDB 太小），生产接 Iceberg/分区。
- 一期不自动执行生产修复；recheck 只在隔离沙箱执行。
- 不破坏现有 289 测试。

## Review Focus

1. **sandbox 缺表不崩**：recheck 的 `run_detection` 各检测器 try/except 隔离（现有 runner 已隔离），缺表只标 -1.0 不抛。
2. **审批→recheck 边**：无高危时 `_route` 走 recheck 而非 report；高危时 approve→recheck→report。
3. **审批 linkage**：approve 的 `remediation_id` 是 pending 下标（非原 remediation 下标），recheck 需重排高危序映射回原 remediation。
4. **clone 文件锁**：recheck 的 `sandbox_fn` 用 `clone_warehouse` 开第二连接，主 conn 空闲应无锁冲突（eval harness 已证明）。
5. **空态**：无异常时 recheck 返回空列表，前端「复检」拍不崩。

---

### Task 1: reversibility 分级（模型 + 确定性规则 + 接入整改）

**Files:**
- Modify: `src/dataquality_agent/models.py`（`Remediation.reversibility`）
- Modify: `src/dataquality_agent/agents/remediate.py`（`classify_reversibility` + 接入）
- Test: `tests/test_remediate.py`

**Interfaces:**
- Produces: `Remediation.reversibility: str = "unknown"`（reversible / reversible_side_effect / irreversible / unknown）；`classify_reversibility(action_type: str, sql: str) -> str`。

- [ ] **Step 1: Write the failing test**

```python
def test_classify_reversibility():
    from dataquality_agent.agents.remediate import classify_reversibility
    assert classify_reversibility("fix_sql", "DROP TABLE orders") == "irreversible"
    assert classify_reversibility("fix_sql", "ALTER TABLE orders DROP col") == "irreversible"
    assert classify_reversibility("fix_sql", "UPDATE products SET weight=0") == "reversible_side_effect"
    assert classify_reversibility("fix_sql", "DELETE FROM orders WHERE order_id IN (...)") == "reversible"
    assert classify_reversibility("ticket", "") == "irreversible"
```

- [ ] **Step 2: Run test → FAIL**（`classify_reversibility` 不存在）

- [ ] **Step 3: Implement** — `models.py` 加 `reversibility: str = "unknown"`；`remediate.py` 加 `classify_reversibility`（规则：非 fix_sql→irreversible；drop/truncate/alter→irreversible；update→reversible_side_effect；insert/delete→reversible；其余→irreversible）。在 `make_remediate_node` 里对每条 remediation 用 `model_copy(update={"reversibility": classify_reversibility(...)})` 落地（含 except 兜底）。

- [ ] **Step 4: Run `tests/test_remediate.py` → PASS**

- [ ] **Step 5: Commit** `feat(remediate): reversibility grading for remediation`

---

### Task 2: RecheckResult 模型 + recheck 节点

**Files:**
- Modify: `src/dataquality_agent/models.py`（`RecheckResult`）
- Create: `src/dataquality_agent/agents/recheck.py`（`make_recheck_node(sandbox_fn, tracer=None)`）
- Test: `tests/test_recheck.py`

**Interfaces:**
- Produces: `RecheckResult(anomaly_type, table, action, risk_level, reversibility, decision, applied, resolved)`；`make_recheck_node(sandbox_fn) -> fn(state) -> {"rechecks": [RecheckResult]}`。

- [ ] **Step 1: Write the failing test** — 用 fake `sandbox_fn`（返回记录 execute 的 adapter）+ 构造 state（anomalies/remediations/approvals），断言：fix_sql 被执行、resolved 判定正确、ticket 不执行、applied 失败标记。

- [ ] **Step 2: Run test → FAIL**（模块/模型不存在）

- [ ] **Step 3: Implement** — `RecheckResult` 模型；`make_recheck_node`：筛要执行的 fix_sql（低/中危自动 + 高危 approved，重排高危序映射 decision）→ `sandbox_fn(tables)` → 逐条 execute（try/except applied）→ `run_detection(adapter)`（无 semantic_model）→ 按 `(type, table)` 对比 → `resolved`。

- [ ] **Step 4: Run `tests/test_recheck.py` → PASS**

- [ ] **Step 5: Commit** `feat(recheck): sandbox recheck node`

---

### Task 3: graph 加边 + wiring 装配 sandbox_fn

**Files:**
- Modify: `src/dataquality_agent/agents/graph.py`（`build_graph` 加 recheck 节点 + 边）
- Modify: `src/dataquality_agent/api/wiring.py`（`sandbox_fn` 装配）
- Test: `tests/test_graph.py`

**Interfaces:**
- Produces: `build_graph(inspect, diagnose, remediate, approve, recheck, report, checkpointer=None)`；`_route` 无高危走 "recheck"。

- [ ] **Step 1: Write the failing test** — 更新现有 `build_graph` 测试传 recheck fn，断言图包含 recheck 边 / 无高危时走 recheck。

- [ ] **Step 2: Run test → FAIL**

- [ ] **Step 3: Implement** — `build_graph` 加 `recheck_fn` 参数 + 节点 + 边（remediate→_route{approve,recheck}、approve→recheck、recheck→report）；`_route` 无高危 return "recheck"；`wiring.build_demo_runtime` 装配 `sandbox_fn`（`clone_warehouse` 到 temp + `DuckDBAdapter(duckdb.connect(tmp))`）并传 `make_recheck_node`。

- [ ] **Step 4: Run `tests/test_graph.py` → PASS**

- [ ] **Step 5: Commit** `feat(graph): wire recheck node into patrol`

---

### Task 4: 前端第 7 拍「复检」

**Files:**
- Modify: `app/index.html`（加第 7 个 beat）
- Modify: `app/assets/app.js`（`renderRecheck` + 导航 + 审批后落到复检拍）
- Modify: `app/assets/app.css`（复检表格样式）

**Interfaces:**
- Consumes: `state.patrol.state.rechecks`（`[{anomaly_type, table, action, reversibility, decision, applied, resolved}]`）。
- Produces: 第 7 拍「复检」表（每条异常：方案→可回滚性→执行？→消除？），绿=消除/红=残留/灰=ticket 不可验证。

- [ ] **Step 1: renderRecheck** — 表渲染（reversibility 中文映射、resolved 红绿、ticket 灰）。
- [ ] **Step 2: 导航** — beat 数 +1，审批后 `showBeat(5)` 落到复检；`renderBeat` 加 recheck。
- [ ] **Step 3: 验证** — `node --check app/assets/app.js`；`tests/test_api.py::test_static_frontend_served` 不回归。

- [ ] **Step 4: Commit** `feat(dashboard): 7th beat recheck`
