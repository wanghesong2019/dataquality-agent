# Demo 可视化 + 组件化改造 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 demo 从「数据 dump」升级成「有叙事、有结论、有前后关联」的可视化（layered DAG 血缘图 + 注入报告 + 各页叙事），并铺组件化接口（血缘 provider + serve 参数）。

**Architecture:** 后端改血缘 provider 接口 + 注入明细 + serve 参数；前端改血缘图（SVG layered DAG，同层同色）、注入报告面板、各页叙事头 + 异常↔归因↔整改索引对齐。保持纯静态无构建。

**Tech Stack:** FastAPI + DuckDB + 纯静态 HTML/CSS/JS（SVG 手绘）。

**Spec:** `docs/superpowers/specs/2026-11-28-demo-visualization-upgrade-design.md`

## Global Constraints

- 纯静态前端，无构建/无图库；血缘图 SVG 手绘。
- 同层同色（ODS `#93A1B1` / DWD `#5B9BD5` / DIM `#65B582` / DWS `#D0A04E` / ADS `#9575C9`），表节点左缘色条 + 层名同色。
- `/warehouse` 返回结构不变（`layers` + `edges`），前端只认节点+边，provider 换源前端零改动。
- 不破坏现有 278 测试；异常↔归因↔整改 靠索引对齐（graph 里按 anomalies 顺序遍历，一一对应）。
- 保留信号青 `#0E9AA7` 唯一强调色；层色/severity 色只表分类/风险，不与强调色冲突。

## Review Focus

1. **注入幂等**：连续点两次「注入故障」不应产生双份故障（前端 reset-first 或后端去重）→ 归 Task 2/5。
2. **血缘图坐标**：节点用 `getBoundingClientRect` 读坐标时，容器滚动/缩放后坐标要相对容器重算，边不错位 → 归 Task 4。
3. **无 anomalies 时血缘图高亮**：干净数仓无 patrol 时高亮为空，不崩 → 归 Task 4。
4. **注入报告与数仓联动**：注入后 faults 里的表能在数仓图高亮/行数变化可感知 → 归 Task 5。
5. **--no-demo 时前端容错**：正式模式不注册 /demo 端点，前端「注入/重置」按钮应隐藏或降级，不白屏 → 归 Task 3/6。

---

### Task 1: 血缘 provider 接口

**Files:**
- Modify: `src/dataquality_agent/data/lineage.py`（加 `LineageProvider` Protocol）
- Modify: `src/dataquality_agent/api/warehouse.py`（`build_warehouse_overview(adapter, lineage=None)`）
- Test: `tests/test_api.py`

**Interfaces:**
- Produces: `build_warehouse_overview(adapter, lineage=None) -> dict`；`lineage` 缺省 `Lineage()`，需有 `.all_edges() -> list[tuple[str,str]]`。

- [ ] **Step 1: Write the failing test**

```python
def test_warehouse_overview_uses_custom_lineage():
    from dataquality_agent.api.warehouse import build_warehouse_overview
    class _A:
        def list_tables(self): return ["a", "b"]
        def row_count(self, t): return 1
    class _L:
        def all_edges(self): return [("b", "a")]
    ov = build_warehouse_overview(_A(), lineage=_L())
    assert ov["edges"] == [("b", "a")]
```

- [ ] **Step 2: Run test → FAIL**（`build_warehouse_overview` 无 `lineage` 参数）

- [ ] **Step 3: Implement** — `lineage.py` 加 `LineageProvider` Protocol；`warehouse.py` 的 `build_warehouse_overview(adapter, lineage=None)` 用 `(lineage or Lineage()).all_edges()`。

- [ ] **Step 4: Run `tests/test_api.py` → PASS**

- [ ] **Step 5: Commit** `refactor(warehouse): injectable lineage provider`

---

### Task 2: 注入报告明细（后端）

**Files:**
- Modify: `src/dataquality_agent/api/demo.py`（`DEMO_SPECS` 每条加 `desc` + `fault_summary(spec)` 助手）
- Modify: `src/dataquality_agent/api/wiring.py`（`_inject` 返回 `{"injected": n, "faults": [...]}`）
- Modify: `src/dataquality_agent/api/main.py`（端点 spread）
- Test: `tests/test_api.py`

**Interfaces:**
- Produces: `DemoController.inject_fn() -> {"injected": int, "faults": [{"type","table","rows","desc"}]}`；`POST /demo/inject` → `{"status":"injected","injected":n,"faults":[...]}`。

- [ ] **Step 1: Write the failing test** — 更新 `test_demo_reset_and_inject_endpoints` 的 inject_fn 返回 `{"injected":5,"faults":[{"type":"duplicate","table":"orders","rows":3,"desc":"d"}]}`，断言端点响应含 `faults`。

- [ ] **Step 2: Run test → FAIL**（端点无 faults）

- [ ] **Step 3: Implement** — `DEMO_SPECS` 每条加 `desc`；`fault_summary(spec)` 取 `table or child_table` + `n` + `desc`；`wiring._inject` 返回 dict；`main.py` 端点 `return {"status":"injected", **demo.inject_fn()}`。

- [ ] **Step 4: Run `tests/test_api.py` → PASS**

- [ ] **Step 5: Commit** `feat(demo): inject endpoint returns fault details`

---

### Task 3: serve 参数（--assertions + --no-demo）

**Files:**
- Modify: `src/dataquality_agent/agents/inspect.py`（`make_inspect_node(adapter, semantic_model=None, assertions_path=None)` 透传）
- Modify: `src/dataquality_agent/api/wiring.py`（`build_runtime/build_demo_runtime(settings, assertions_path=None)` 透传）
- Modify: `src/dataquality_agent/cli.py`（`serve` 加 `--assertions`、`--no-demo`）
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `dqagent serve --dir <d> [--assertions <yaml>] [--no-demo]`；`--no-demo` 时不注册 demo 端点。

- [ ] **Step 1: Write the failing test** — `test_serve_assertions_passed`（monkeypatch build_demo_runtime，断言 settings/assertions 传入）；`test_serve_no_demo`（断言 create_app 收到 demo=None）。

- [ ] **Step 2: Run test → FAIL**（参数未透传）

- [ ] **Step 3: Implement** — inspect/wiring/cli 透传 `assertions_path`；`_cmd_serve` 解析 `--assertions`/`--no-demo`，`--no-demo` 时 `create_app(..., demo=None)` 但仍传 warehouse。

- [ ] **Step 4: Run `tests/test_cli.py` → PASS**

- [ ] **Step 5: Commit** `feat(cli): serve --assertions and --no-demo`

---

### Task 4: 血缘图 layered DAG（前端）

**Files:**
- Modify: `app/assets/app.js`（`renderWarehouse` 重写为图）
- Modify: `app/assets/app.css`（层色、节点、边样式）

**Interfaces:**
- Consumes: `GET /warehouse` 的 `layers` + `edges`；`state.patrol.state.anomalies[].table` 高亮。
- Produces: 五层横向 layered DAG（同层同色、节点=表名+行数、SVG 边、异常表红点）。

- [ ] **Step 1: 布局 + 节点** — 5 层横向 flex，层名色条 + 表节点（同层同色左缘）；节点渲染后读 `getBoundingClientRect` 存坐标。

- [ ] **Step 2: SVG 边** — 绝对定位 `<svg>`，按 edges 画上游→下游贝塞尔曲线（源右缘→目标左缘）。

- [ ] **Step 3: 异常高亮 + 空态** — `state.patrol` 的 anomalies 命中的表节点加红点；无 patrol 时不崩。

- [ ] **Step 4: 验证** — `node --check app/assets/app.js`；`tests/test_api.py::test_static_frontend_served` 不回归。

- [ ] **Step 5: Commit** `feat(dashboard): layered DAG lineage graph with per-layer color`

---

### Task 5: 注入报告面板（前端）

**Files:**
- Modify: `app/assets/app.js`（`inject()` 后渲染 faults 报告 + 刷新数仓图）
- Modify: `app/assets/app.css`

**Interfaces:**
- Consumes: `POST /demo/inject` 响应的 `faults: [{type,table,rows,desc}]`。
- Produces: 注入后「注入报告」面板列出 5 类故障明细；注入前先 reset（幂等）。

- [ ] **Step 1: 注入前 reset** — `inject()` 先 `POST /demo/reset` 再 `POST /demo/inject`（防双份）。

- [ ] **Step 2: 报告面板** — 注入后渲染「已注入 5 类故障」清单（type 中文映射 + table + rows + desc）。

- [ ] **Step 3: 验证** — `node --check`；冒烟。

- [ ] **Step 4: Commit** `feat(dashboard): inject fault report panel`

---

### Task 6: 各页叙事（前端）

**Files:**
- Modify: `app/assets/app.js`（renderDetection/Diagnosis/Remediation/Approval 加叙事头 + 大字结论 + 索引对齐）
- Modify: `app/assets/app.css`

**Interfaces:**
- Produces: 每页叙事头（标题 + 大字结论 + 一句话）+ 归因/整改卡片标注对应异常（`type · table`）。

- [ ] **Step 1: 叙事头 + 大字结论** — 四页按 spec 文案加叙事头（检测「检出 N 条」/归因「N 条已定位」/整改「N 条方案 · M 条高危」/审批「M 条高危只提案」）。

- [ ] **Step 2: 索引对齐标注** — 归因/整改卡片用 `anomalies[i]` 标注对应异常（第 i 条一一对应）。

- [ ] **Step 3: 验证** — `node --check`；冒烟。

- [ ] **Step 4: Commit** `feat(dashboard): per-step narrative headers + anomaly linkage`

---

## Self-Review Notes

- Spec 4 块 → Task 1(provider)/2+5(注入)/4(血缘图)/6(叙事)/3(serve)。
- 同层同色 → Task 4 + Global Constraints。
- 升级接口（provider 换源前端零改动）→ Task 1（后端）+ `/warehouse` 结构不变。
- 注入幂等 → Review Focus 1 → Task 5 Step 1（inject 前 reset）。
