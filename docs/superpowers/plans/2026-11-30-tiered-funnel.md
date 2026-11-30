# 三级漏斗调度（版本2）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `run_detection` 从「9 检测器扁平全跑」升级为「L0→L1→L2 三段显式调度 + 表级短路 + L2 白名单门控 + LIMIT 采样 + 可观测」，兑现简历「漏斗逐级升级」承诺。

**Architecture:** 轻量改动（净增 ~100-150 行），不引入 DAG 框架。核心是 `l0_table_availability` 检测器产出 `fatal_tables`/`empty_tables` 写进 `ctx`，后续检测器读 `ctx` 跳过。

**Tech Stack:** Python 3.11、pytest；复用现有 `Anomaly`/`Evidence`/`WarehouseAdapter`。

**Spec:** `docs/superpowers/specs/2026-11-30-tiered-funnel-design.md`

## Global Constraints

- `schema_drift` 保持 L1，不动归属（不破坏现有 l1 断言）。
- 表级短路区分 `table_missing`（绝对 fatal）与 `empty_table`（支持 `allow_empty` 白名单）。
- L2 只在白名单表 + 非 fatal/empty/skip_l2 时触发；采样 `LIMIT 30`。
- `grey_zone_tables` 只预留空集合接口，本期不实现灰区阈值。
- 351 现有测试全绿 + 新增 5-8 个漏斗/短路单测。

## Review Focus

1. **`describe_table` 抛异常**：表不可访问（权限/损坏）→ 视同 `table_missing`，不 crash。
2. **`allow_empty` 白名单**：豁免表空表时不产 `empty_table` 异常、也不进 empty_tables。
3. **自定义 `detectors` 参数**：`run_detection(detectors=...)` 传入自定义注册表时，三段分桶仍按 `name` 前缀正确分组（无 `l0_` 前缀的检测器归入 L0 兜底）。
4. **空表跳过明细 L0 但保留 L1**：`empty_tables` 只抑制明细断言 + L2，`freshness`/`lineage_break` 照常。
5. **`semantic_model=None`**：L2 无论门控如何，仍保持「无 model 跳过」的现状。

---

### Task 1: `check_table_availability`（rules.py，L0 首位）

**Files:**
- Modify: `src/dataquality_agent/detection/rules.py`（新增 `check_table_availability`）
- Test: `tests/test_runner.py`（或新增 `tests/test_table_availability.py`）

**Interfaces:**
- Produces: `check_table_availability(adapter, tables: list[str], allow_empty: set[str] | None = None) -> tuple[list[Anomaly], set[str], set[str]]`（返回 anomalies + fatal_tables + empty_tables）。

- [ ] **Step 1: 写失败测试** — `test_table_missing`（`describe_table` 返回空 → `table_missing` 异常 + fatal）；`test_empty_table`（`COUNT(*)=0` → `empty_table` 异常 + empty）；`test_allow_empty_exempts`（白名单表空不报不标）；`test_present_table_no_anomaly`；`test_describe_raises_is_missing`（`describe_table` 抛异常 → 视同 missing）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_runner.py -q`，预期 FAIL（`check_table_availability` 不存在）。

- [ ] **Step 3: 实现**：按 spec §2.2 写 `check_table_availability`（表不存在/空表判定 + allow_empty + 异常隔离）。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_runner.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/detection/rules.py tests/test_runner.py && git commit -m "feat(detection): l0 table availability check (missing/empty + allow_empty)"`

### Task 2: `run_detection` 三段分层调度（runner.py）

**Files:**
- Modify: `src/dataquality_agent/detection/runner.py`（分桶 L0/L1/L2 顺序执行 + ctx 短路字段 + report.stats 计数）
- Test: `tests/test_runner.py`

**Interfaces:**
- Consumes: `check_table_availability`（Task 1）。
- Produces: `run_detection` 三段调度，`ctx` 增 `fatal_tables`/`empty_tables`/`skip_l2_tables`/`grey_zone_tables`；`DetectionReport.stats` 增 `l0_fatal_tables`/`l1_skipped_tables`/`l2_skipped_tables`。

- [ ] **Step 1: 写失败测试** — 用 mock adapter：`test_run_detection_orders_layers`（记录 detector 执行顺序，断言 l0 全在 l1 前、l1 全在 l2 前）；`test_fatal_table_skips_l1_l2`（某表 table_missing 后，L1/L2 检测器不为该表产出异常）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_runner.py -q`，预期 FAIL（无分层调度/无短路）。

- [ ] **Step 3: 实现**：`run_detection` 按 `name` 前缀 `l0_/l1_/l2_` 分桶三段执行；L0 首位插 `l0_table_availability`，把 fatal/empty 写 `ctx`；report.stats 记短路计数。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_runner.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/detection/runner.py tests/test_runner.py && git commit -m "feat(detection): three-phase L0→L1→L2 scheduling with table-level short-circuit"`

### Task 3: L1/L2 读短路 + L2 门控采样（stats.py + semantic.py）

**Files:**
- Modify: `src/dataquality_agent/detection/stats.py`（schema_drift 高危 → skip_l2_tables；L1 读 fatal_tables）
- Modify: `src/dataquality_agent/detection/semantic.py`（读配置表 + fatal/empty/skip_l2 + LIMIT 30 采样）
- Test: `tests/test_runner.py`、`tests/test_semantic.py`（若有）

**Interfaces:**
- Consumes: `ctx["fatal_tables"]`/`ctx["empty_tables"]`/`ctx["skip_l2_tables"]`。
- Produces: L2 只在白名单表 + 非致命表触发；采样改 LIMIT 30。

- [ ] **Step 1: 写失败测试** — `test_schema_drift_high_skips_l2`（关键列缺失的 schema_drift → 该表进 skip_l2、不跑 L2）；`test_l2_only_runs_whitelist_tables`（L2 只对 dwd_orders/dwd_order_items 触发，不对其他表）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_runner.py -q`，预期 FAIL。

- [ ] **Step 3: 实现**：`detect_schema_drift` 高危（期望列 removed）时写 `ctx["skip_l2_tables"]`；`run_semantic_checks` 读 ctx 门控 + LIMIT 30。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_runner.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/detection/stats.py src/dataquality_agent/detection/semantic.py tests/test_runner.py && git commit -m "feat(detection): schema-drift high blocks L2; L2 whitelist gating + LIMIT 30 sampling"`

### Task 4: 全量回归 + 文档

**Files:**
- Modify: `docs/agent-interview-guide.md`（§检测部分补漏斗调度诚实口径）
- Test: 全量 `pytest -q`

- [ ] **Step 1: 全量回归**：`.venv/Scripts/python.exe -m pytest -q`，预期 351+ 全绿（新增测试后 ~360）。

- [ ] **Step 2: 文档**：interview-guide 检测节补「三层分桶 + 表级短路 + L2 白名单门控」的代码出处 + 诚实边界（列级短路/灰区唤醒排后）。

- [ ] **Step 3: Commit**：`git add docs/agent-interview-guide.md && git commit -m "docs: tiered-funnel scheduling in interview guide"`

## 说明

- 合并与分支收口已完成（master 已 fast-forward 到 8967e33、GitHub 已推、feat/tiered-funnel 已建）。
- 本计划完成后走 finishing-a-development-branch（feat/tiered-funnel → master）。
