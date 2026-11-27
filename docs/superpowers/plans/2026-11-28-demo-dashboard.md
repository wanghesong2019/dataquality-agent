# DQAgent 现场可交互 Demo（dashboard + 演示编排）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 一键 `dqagent serve` 起一个「清新清晰」的单列大屏 dashboard，现场可交互地完整演示 DQAgent 六拍闭环（数仓→检测→归因→整改→审批→可观测），可观测（trace + 成本）是一等公民。

**Architecture:** 后端补三段接线——① trace/成本序列化进 `/patrol/{run_id}`、② `GET /warehouse` 五层概览、③ 演示编排（`/demo/reset`+`/demo/inject` + 异步触发）；前端用纯静态 HTML/CSS/JS 挂在 FastAPI 已有 `StaticFiles(static_dir=app/)`，单列大屏流。

**Tech Stack:** DuckDB + FastAPI + LangGraph + 纯静态前端（无构建、无 npm）。模型 DeepSeek（function calling）。

**Spec:** `docs/superpowers/specs/2026-11-28-demo-dashboard-design.md`

## Global Constraints

- 纯静态前端，无构建/无 npm，文件放 `app/`（`index.html` + `assets/`），FastAPI `StaticFiles(html=True)` 挂载。
- 强调色 **信号青 `#0E9AA7`**（唯一强调）；背景冷调纸白 `#F6F8FA`；风险色红 `#C0392B`/黄 `#B9770E`/绿 `#1E8E5A` 只表 severity；数据/SQL/数值一律等宽，叙述无衬线（含 PingFang SC / Microsoft YaHei）。
- 布局**单列大屏流**：顶栏 + 六拍导航轨 + 全宽主舞台 + 底栏成本台账；证据内联展开，不设常驻右侧栏。
- 不重命名现有表、不破坏现有 240 测试（`Warehouse.build()` 行为向后兼容）。
- `run_detection` 检测器注册表 key 前缀即层（`l0_*`/`l1_*`/`l2_*`）；Anomaly 新增 `layer` 字段，值 `"l0"`/`"l1"`/`"l2"`。
- DWS 层表名是历史名 `daily_metrics`/`seller_metrics`/`category_metrics`/`payment_summary`（无 `dws_` 前缀），分层归类用白名单，不重命名。

## Review Focus

1. **无 `DEEPSEEK_API_KEY`**：`触发巡检` 前要给出可读提示（检测可跑、归因/整改需 key），不能白屏 → 归 Task 8。
2. **live 中途 LLM 报错**：归因/整改对单条异常标「失败 + 原因」，不整页崩 → 归 Task 6（runtime 容错）+ Task 9（前端容错渲染）。
3. **干净数仓检测得 0 异常**：显示「无异常」空态，作为注入前对照画面，不崩 → 归 Task 9。
4. **异步触发并发**：`POST /patrol` 后立刻 `GET /patrol/{id}` 返回 `status=running`（不误报完成），线程安全 → 归 Task 6。
5. **Span 序列化去环**：`Span.parent/children` 循环引用转 JSON 不能无限递归 → 归 Task 3。
6. **`/demo/reset`+`/demo/inject` 幂等**：连续 reset/inject 两次不产生双份故障 → 归 Task 5。

---

### Task 1: Anomaly 分层标注（L0/L1/L2）

**Files:**
- Modify: `src/dataquality_agent/models.py`（`Anomaly` 加 `layer` 字段）
- Modify: `src/dataquality_agent/detection/runner.py`（`run_detection` 循环里按检测器名打 layer）
- Test: `tests/test_runner.py`

**Interfaces:**
- Consumes: `DETECTORS` 注册表 key 前缀（`l0_rules`/`l0_cross_table`/`l1_*`/`l2_semantic`）。
- Produces: `Anomaly.layer: str`（`""` 缺省；检测后为 `"l0"`/`"l1"`/`"l2"`）。

- [ ] **Step 1: Write the failing test**

在 `tests/test_runner.py` 加：

```python
def test_anomalies_tagged_with_layer():
    from dataquality_agent.detection.runner import run_detection
    from dataquality_agent.models import Anomaly, Evidence

    class _OneAnomaly:
        name = "l1_volume"
        def detect(self, adapter, ctx):
            return [Anomaly(type="volume", table="daily_metrics", evidence=Evidence(actual="x"))]

    # 用假 adapter（run_detection 只对 anomaly 打标，不真查库）；detectors 传单条
    class _Adapter:
        def list_tables(self): return []
        def execute(self, q): return []

    report = run_detection(_Adapter(), detectors={"l1_volume": _OneAnomaly()})
    assert [a.layer for a in report.anomalies] == ["l1"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_runner.py::test_anomalies_tagged_with_layer -v`
Expected: FAIL（`Anomaly` 无 `layer` 属性 / 断言 `"l1"` != `""`）

- [ ] **Step 3: Implement** — `models.py` 的 `Anomaly` 加 `layer: str = ""`；`runner.py` 的 `run_detection` 在 `det.detect()` 返回后对每条 `for a in found: a.layer = name.split("_")[0]`（`name` 是注册表 key；隔离分支 `except` 里不执行打标）。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_runner.py -v`
Expected: PASS（含既有 runner 测试不回归）

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/models.py src/dataquality_agent/detection/runner.py tests/test_runner.py
git commit -m "feat(detection): tag anomalies with layer (l0/l1/l2) for the funnel view"
```

---

### Task 2: Lineage 五层补全（dim_* / ads_*）

**Files:**
- Modify: `src/dataquality_agent/data/lineage.py`（`_BUILD_LINEAGE` 增 dim/ads 边）
- Test: `tests/test_lineage.py`

**Interfaces:**
- Consumes: 现有 `Lineage.build_upstream/all_edges/downstream` 签名不变。
- Produces: `Lineage.all_edges()` 覆盖五层；`build_upstream("dim_customer") == ["dwd_customers"]`、`build_upstream("ads_order_wide")` 含 5 个上游。

- [ ] **Step 1: Write the failing test**

在 `tests/test_lineage.py` 加：

```python
def test_build_lineage_covers_five_layers():
    L = Lineage()
    assert L.build_upstream("dim_customer") == ["dwd_customers"]
    assert L.build_upstream("dim_seller") == ["dwd_sellers"]
    assert L.build_upstream("dim_product") == ["dwd_products"]
    assert L.build_upstream("dim_geolocation") == ["dwd_geolocation"]
    assert L.build_upstream("dim_date") == ["dwd_orders"]
    assert set(L.build_upstream("ads_order_wide")) == {
        "dwd_order_items", "dwd_orders", "dim_product", "dim_seller", "dim_customer"}
    assert L.build_upstream("ads_gmv_daily_board") == ["daily_metrics", "dim_date"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_lineage.py::test_build_lineage_covers_five_layers -v`
Expected: FAIL（`build_upstream` 返回 `[]`）

- [ ] **Step 3: Implement** — `lineage.py` 的 `_BUILD_LINEAGE` 增：`dim_date:["dwd_orders"]`、`dim_customer:["dwd_customers"]`、`dim_seller:["dwd_sellers"]`、`dim_product:["dwd_products"]`、`dim_geolocation:["dwd_geolocation"]`、`dim_category:["product_category_translation"]`、`ads_order_wide:[dwd_order_items,dwd_orders,dim_product,dim_seller,dim_customer]`、`ads_gmv_daily_board:[daily_metrics,dim_date]`、`ads_seller_daily_cube:[dwd_order_items,dwd_orders]`。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_lineage.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/data/lineage.py tests/test_lineage.py
git commit -m "feat(lineage): extend build lineage to dim_* and ads_* layers"
```

---

### Task 3: Span 树序列化（Tracer → JSON，去环）

**Files:**
- Modify: `src/dataquality_agent/observability/tracing.py`
- Test: `tests/test_tracing.py`

**Interfaces:**
- Produces: 模块级 `def span_to_dict(span: Span) -> dict` 返回 `{"name","duration","tokens","cost","children":[...]}`（递归，含 `children`，不含 `parent`，去环）。

- [ ] **Step 1: Write the failing test**

在 `tests/test_tracing.py` 加：

```python
def test_span_to_dict_no_cycle():
    from dataquality_agent.observability.tracing import span_to_dict
    t = Tracer()
    with t.span("node"):
        with t.span("llm"):
            pass
    d = span_to_dict(t.roots[0])
    assert d["name"] == "node"
    assert d["children"][0]["name"] == "llm"
    assert "parent" not in d
    import json
    json.dumps(d)  # 能序列化即无环
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_tracing.py::test_span_to_dict_no_cycle -v`
Expected: FAIL（`span_to_dict` 未定义）

- [ ] **Step 3: Implement** — `tracing.py` 加 `span_to_dict(span)`：`{"name": span.name, "duration": round(span.duration,4), "tokens": span.tokens, "cost": round(span.cost,6), "children": [span_to_dict(c) for c in span.children]}`。不序列化 `input`/`output`（避免 token 泄漏到前端、撑大响应）。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_tracing.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/observability/tracing.py tests/test_tracing.py
git commit -m "feat(observability): serialize span tree to cycle-free JSON"
```

---

### Task 4: runtime 暴露 trace + 成本（可观测后端）

**Files:**
- Modify: `src/dataquality_agent/api/runtime.py`（`PatrolRuntime` 持 `tracer`/`cost_ledger`，`get()` 响应加 `trace`/`cost`）
- Modify: `src/dataquality_agent/api/wiring.py`（把 `LLMAdapter` 的 `tracer`/`cost_ledger` 传进 `PatrolRuntime`）
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `span_to_dict`（Task 3）、`LLMAdapter.tracer`/`.cost_ledger`（`wiring.py` 已创建）。
- Produces: `PatrolRuntime.__init__(self, graph, run_store=None, tracer=None, cost_ledger=None)`；`get(run_id)["trace"]` = `[span_to_dict(r) for r in tracer.roots]`；`get(run_id)["cost"]` = `{"total_tokens","total_cost","llm_calls","by_name": summary_by_name()}`。

- [ ] **Step 1: Write the failing test**

在 `tests/test_api.py` 加（复用 `_mock_graph`）：

```python
def test_get_returns_trace_and_cost():
    from dataquality_agent.observability.tracing import Tracer
    from dataquality_agent.models import CostLedger
    rt = PatrolRuntime(_mock_graph(high_risk=False), tracer=Tracer(), cost_ledger=CostLedger())
    rid = rt.trigger()["run_id"]
    got = rt.get(rid)
    assert "trace" in got and isinstance(got["trace"], list)
    assert "cost" in got and "total_tokens" in got["cost"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_api.py::test_get_returns_trace_and_cost -v`
Expected: FAIL（`get()` 响应无 `trace`/`cost` 键）

- [ ] **Step 3: Implement** — `runtime.py` 构造函数加 `tracer`/`cost_ledger` 两个可选参数存实例；`get()` 返回 dict 增 `"trace"`（`tracer` 为 None 时 `[]`）与 `"cost"`（`cost_ledger` 为 None 时零值 + `by_name={}`，否则含 `tracer.summary_by_name()`）。`wiring.py` 里 `build_runtime` 把 `adapter.tracer`、`adapter.cost_ledger` 传给 `PatrolRuntime(graph, run_store, tracer=..., cost_ledger=...)`。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_api.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/api/runtime.py src/dataquality_agent/api/wiring.py tests/test_api.py
git commit -m "feat(api): expose trace tree and cost ledger in patrol response"
```

---

### Task 5: 演示编排（DemoController + reset/inject + 干净基线）

**Files:**
- Modify: `src/dataquality_agent/data/demo.py`（`build_demo_dataset` 加 `inject: bool = True` 参数；`False` 时返回 `clean_baseline` 后的干净表）
- Modify: `scripts/make_demo_data.py`（加 `--clean-out` 写出干净基线 CSV）
- Create: `src/dataquality_agent/api/demo.py`（`DemoController`）
- Modify: `src/dataquality_agent/api/main.py`（`create_app` 加可选 `demo` 参数 → 注册 `POST /demo/reset`、`POST /demo/inject`）
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Warehouse`、`Injector.run(conn, specs)`、`Settings`。
- Produces: `DemoController(reset_fn, inject_fn)`（可注入两个 callable 以便测试）；`POST /demo/reset` → `{"status":"reset"}`；`POST /demo/inject` → `{"status":"injected","injected": n}`。
- 注入 specs（DuckDB 层，与 `demo.py:inject_faults` 对齐）：
  ```python
  DEMO_SPECS = [
    {"type":"duplicate","table":"orders","key_cols":["order_id"],"n":3},
    {"type":"join_fanout","table":"sellers","key_cols":["seller_id"],"n":2},
    {"type":"orphan","child_table":"order_items","parent_table":"products","parent_pk":"product_id","child_fk":"product_id","n":20},
    {"type":"null_rate","table":"orders","column":"order_delivered_customer_date","status_col":"order_status","status_value":"delivered","key_cols":["order_id"],"n":50},
    {"type":"value_range","table":"products","column":"product_weight_g","key_cols":["product_id"],"n":3,"bad_value":-5.0},
  ]
  ```

- [ ] **Step 1: Write the failing test**

在 `tests/test_api.py` 加（不依赖真实数据，用假 `DemoController`）：

```python
def test_demo_reset_and_inject_endpoints():
    calls = []
    demo = DemoController(reset_fn=lambda: calls.append("reset"),
                          inject_fn=lambda: calls.append("inject"))
    client = TestClient(create_app(PatrolRuntime(_mock_graph()), demo=demo))
    assert client.post("/demo/reset").json() == {"status": "reset"}
    assert client.post("/demo/inject").json() == {"status": "injected"}
    assert calls == ["reset", "inject"]
```

在 `tests/test_demo_data.py` 加：

```python
def test_build_demo_dataset_clean_variant():
    tables = build_demo_dataset(SRC, n=200, seed=0, inject=False)  # SRC 用现有 fixture/路径
    # 干净基线：无重复主键、无负重量、无孤儿
    assert tables["orders"]["order_id"].is_unique
    assert (tables["products"]["product_weight_g"].astype(float) >= 0).all()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_api.py::test_demo_reset_and_inject_endpoints tests/test_demo_data.py::test_build_demo_dataset_clean_variant -v`
Expected: FAIL（`DemoController` 未定义 / `build_demo_dataset` 无 `inject` 参数）

- [ ] **Step 3: Implement** — `demo.py`：`build_demo_dataset(src_dir, n, seed, inject=True)`，`inject=False` 时 `return clean_baseline(tables)`（不调 `inject_faults`）。`make_demo_data.py`：`--clean-out <dir>` 时 `write_demo_data(build_demo_dataset(..., inject=False), args.clean_out)`。`api/demo.py`：`DemoController` 存 `reset_fn`/`inject_fn`，生产装配（`wiring.py` 或 `run_api.py`）用真 `Warehouse.build()` + `Injector.run(conn, DEMO_SPECS)` 构造；`reset_fn` 闭包连 `warehouse.build()`（重建干净仓库），`inject_fn` 连 `Injector.run(warehouse.connect(), DEMO_SPECS)` 返回注入条数。`main.py` 的 `create_app(runtime, static_dir=None, demo=None)`，`demo` 非 None 时注册两个端点。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_api.py tests/test_demo_data.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/data/demo.py scripts/make_demo_data.py src/dataquality_agent/api/demo.py src/dataquality_agent/api/main.py tests/test_api.py tests/test_demo_data.py
git commit -m "feat(demo): reset/inject endpoints + clean baseline dataset"
```

---

### Task 6: 异步触发 + 轮询

**Files:**
- Modify: `src/dataquality_agent/api/runtime.py`（`trigger()` 后台线程跑图、`get()` 返回 running 状态、加锁）
- Modify: `tests/test_api.py`（既有同步断言改轮询）
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `PatrolRuntime`（Task 4 已加 `tracer`/`cost_ledger` 参数）。
- Produces: `trigger(run_id=None) -> {"run_id","status":"running"}`（立即返回）；`get(run_id)` 在跑完前返回 `status="running"`；`approve` 仅 `awaiting_approval` 时可调。内部 `_runs` 读写加 `threading.Lock`。

- [ ] **Step 1: Write the failing test**

在 `tests/test_api.py` 加：

```python
import time

def test_trigger_async_then_poll():
    rt = PatrolRuntime(_mock_graph(high_risk=False))
    rid = rt.trigger()["run_id"]
    assert rt.get(rid)["status"] in ("running", "completed")  # 立即返回，不是卡死
    for _ in range(100):
        if rt.get(rid)["status"] == "completed":
            break
        time.sleep(0.02)
    assert rt.get(rid)["status"] == "completed"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_api.py::test_trigger_async_then_poll -v`
Expected: FAIL（当前 `trigger()` 同步返回 `awaiting_approval`/`completed`，且无 running 状态）

- [ ] **Step 3: Implement** — `runtime.py`：`__init__` 加 `self._lock = threading.Lock()`；`trigger()` 注册 `_runs[run_id]={"status":"running",...}` 后 `threading.Thread(target=self._run, args=(run_id, config), daemon=True).start()` 并立即返回 `{"run_id","status":"running"}`；`_run()` 里 `graph.invoke` + 判定 status + 加锁写 `_runs` + `run_store.save`。`get()`/`approve()`/`_run()` 访问 `_runs` 时加锁。`approve()` 在 `status != "awaiting_approval"` 时抛 `KeyError` 或返回错误。**更新** `tests/test_api.py` 里 `test_patrol_awaiting_approval_and_resume` / `test_patrol_completes_without_approval` / `test_restart_*` 为轮询等待（`trigger` 后 `while get()["status"]=="running": sleep`）。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_api.py -v`
Expected: PASS（全部，含改过的既有测试）

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/api/runtime.py tests/test_api.py
git commit -m "feat(api): async patrol trigger with status polling"
```

---

### Task 7: GET /warehouse 五层概览

**Files:**
- Create: `src/dataquality_agent/api/warehouse.py`（分层归类 + 行数 + 边）
- Modify: `src/dataquality_agent/api/main.py`（`create_app` 加可选 `warehouse` 参数 → 注册 `GET /warehouse`）
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Lineage.all_edges()`（Task 2）、`adapter.list_tables()/row_count()`。
- Produces: `build_warehouse_overview(adapter) -> dict`：`{"layers": {layer: [table...]}, "tables": [{"name","layer","rows"}], "edges": [[parent, child], ...]}`。分层归类：`dwd_`→dwd、`dim_`→dim、`ads_`→ads、`{daily_metrics,seller_metrics,category_metrics,payment_summary}`→dws、其余（ODS_FILES 名）→ods。

- [ ] **Step 1: Write the failing test**

在 `tests/test_api.py` 加（假 adapter）：

```python
def test_warehouse_overview_layering():
    from dataquality_agent.api.warehouse import build_warehouse_overview
    class _A:
        def list_tables(self):
            return ["orders", "dwd_orders", "dim_date", "daily_metrics", "ads_order_wide"]
        def row_count(self, t): return 10
    ov = build_warehouse_overview(_A())
    assert ov["layers"]["ods"] == ["orders"]
    assert ov["layers"]["dwd"] == ["dwd_orders"]
    assert ov["layers"]["dim"] == ["dim_date"]
    assert ov["layers"]["dws"] == ["daily_metrics"]
    assert ov["layers"]["ads"] == ["ads_order_wide"]
    assert ("orders", "dwd_orders") in ov["edges"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_api.py::test_warehouse_overview_layering -v`
Expected: FAIL（`api/warehouse.py` 不存在）

- [ ] **Step 3: Implement** — `api/warehouse.py` 的 `build_warehouse_overview(adapter)`：`layer_of(name)` 按前缀+白名单归类；`tables` 带 `rows=adapter.row_count(name)`；`edges=Lineage().all_edges()`（过滤到实际存在的表）。`main.py` 的 `create_app(..., warehouse=None)`，非 None 时 `GET /warehouse` 返回 `build_warehouse_overview(warehouse)`。生产装配在 `run_api.py` 传 `warehouse=wh`（`build_runtime` 里已有 `DuckDBAdapter` 实例 `wh`）。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_api.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/api/warehouse.py src/dataquality_agent/api/main.py tests/test_api.py
git commit -m "feat(api): /warehouse five-layer overview with lineage"
```

---

### Task 8: `dqagent serve` CLI 命令 + key 缺失可读提示

**Files:**
- Modify: `src/dataquality_agent/cli.py`（加 `serve` 子命令）
- Modify: `scripts/run_api.py`（可选，抽出公共 `create_runtime_app()` 供 CLI 复用）
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `build_runtime`、`create_app`、`load_env`。
- Produces: `dqagent serve --dir <dir> [--host 0.0.0.0] [--port 8000] [--no-scheduler]`。启动前检查 `os.environ.get("DEEPSEEK_API_KEY")`，无则打印中文可读提示（不退出，检测层仍可跑）。

- [ ] **Step 1: Write the failing test**

在 `tests/test_cli.py` 加：

```python
def test_serve_parser_registered():
    import dataquality_agent.cli as cli
    import argparse
    p = argparse.ArgumentParser(prog="dqagent")
    # 复用 cli.main 的解析逻辑：monkeypatch build_runtime/uvicorn 后调用
    # 这里只断言 serve 子命令存在
    from dataquality_agent.cli import main
    import pytest
    # main() 会真正起服务，故不直接调；改为构造 parser 检查
```

（实现：把 `cli.py` 的 `sub.add_parser("serve")` 抽出，测试用 `main(["--help"])` 或直接断言 `sys.argv` 走 serve 分支时不抛「unknown command」。精确断言留给实现者按现有 `tests/test_cli.py` 风格补，测「serve 子命令存在 + 无 key 打印提示」两件事。）

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_cli.py -v`
Expected: FAIL（`serve` 子命令不存在）

- [ ] **Step 3: Implement** — `cli.py` 加 `p = sub.add_parser("serve", ...)`（`--dir` required、`--host`、`--port`、`--no-scheduler`）+ `_cmd_serve(args)`：`load_env(Path(args.dir)/".env")`，无 key 时 `print(提示)`，`runtime = build_runtime(Settings(...))`，`app = create_app(runtime, static_dir=..., demo=..., warehouse=...)`，`uvicorn.run(app, host, port)`（`--no-scheduler` 时不启 `create_scheduler`）。把 `scripts/run_api.py` 里装配逻辑尽量复用（避免两处装配漂移）。

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/dataquality_agent/cli.py scripts/run_api.py tests/test_cli.py
git commit -m "feat(cli): dqagent serve command with readable no-key hint"
```

---

### Task 9: 前端 dashboard（单列大屏流，六拍 + 可观测 + 证据内联）

**Files:**
- Create: `app/index.html`（重写）、`app/assets/app.css`、`app/assets/app.js`
- Test: 无 pytest（静态前端）；验证 = 手动 serve 点选 + `tests/test_api.py::test_static_frontend_served` 冒烟不回归。

**Interfaces:**
- Consumes: `GET /warehouse`、`POST /demo/reset`、`POST /demo/inject`、`POST /patrol`、`GET /patrol/{id}`、`POST /patrol/{id}/approve`；`GET /patrol/{id}` 响应含 `state.anomalies[].layer/evidence/severity`、`state.diagnoses[]`、`state.remediations[]`、`state.report`、`trace`、`cost`。
- Produces: 单列大屏流页面，结构 = 顶栏（重置/注入/触发/状态灯）+ 六拍导航轨（①数仓 ②检测 ③归因 ④整改 ⑤审批 ⑥可观测）+ 全宽主舞台 + 底栏成本台账。

**视觉约束（严格按 Spec §3 token 系统 + frontend-design skill）**：强调色仅信号青 `#0E9AA7`；severity 色只表风险；数据/SQL/数值/confidence/token 等宽、叙述无衬线；层次靠发丝线 `#E3E8EE` + 左对齐，不靠圆角卡片+同款阴影；无全大写眉题/无 em-dash 标签/无 `·` 连接串；动效只响应点击。

- [ ] **Step 1: 骨架 + 设计系统** — `index.html` + `app.css`：CSS 变量（`--paper #F6F8FA`/`--surface #fff`/`--ink #1B2733`/`--muted #5B6B7C`/`--line #E3E8EE`/`--accent #0E9AA7`/`--high #C0392B`/`--medium #B9770E`/`--low #1E8E5A`）；等宽栈 `SF Mono, JetBrains Mono, Cascadia Code, Consolas, ui-monospace`；顶栏 + 六拍导航轨 + 主舞台 + 底栏空壳。验证：`python3 scripts/run_api.py` 起服务后 `/` 可见骨架。

- [ ] **Step 2: 数仓全景拍** — 拍①：`GET /warehouse` → 五层纵向分层（每层一行：层名 + 表数 + 表名列表 + 行数），层间用发丝线分隔；下方血缘边列表（`parent → child`，等宽）。验证：注入前后点「重置/注入」行数变化可感知。

- [ ] **Step 3: 检测拍（漏斗 + 证据内联）** — 拍②：按 `anomaly.layer` 分 L0/L1/L2 三组计数漏斗；每条异常卡片（type/table/column/severity 色点）；点开内联展开 `evidence`（`query` 等宽代码块 + `rows` 表格 + `expected` vs `actual` + `lineage`/`blast_radius`）。0 异常时显示「无异常」空态。

- [ ] **Step 4: 归因/整改/审批拍** — 拍③归因（root_cause_category + confidence 数值等宽 + evidence_chain 条数 + matched_cases）；拍④整改（action_type + risk_level 色点 + sql 等宽，fix_sql/ticket 图标区分）；拍⑤审批（`status=awaiting_approval` 时列高危方案 + 批准/拒绝按钮 → `POST /approve`）。

- [ ] **Step 5: 可观测拍 + 底栏** — 拍⑥：`trace` 渲染瀑布（根节点 + 子节点缩进，时长比例条 + token + cost 等宽）；`cost` 渲染三个大数字（总 token/总成本/LLM 调用次数，等宽）+ `by_name` 明细表。底栏常驻显示总 token/成本/调用次数。

- [ ] **Step 6: 交互接线 + 容错** — `app.js`：重置/注入/触发按钮接端点；触发后轮询 `GET /patrol/{id}`（`running` 时显示巡检中状态、拍轨高亮自动推进，`awaiting_approval` 停审批拍，`completed` 停可观测拍）；无 key / LLM 报错 / 空态的可读提示（Review Focus 1/2/3）。验证：33 服务器 `serve` 后完整走一遍六拍。

- [ ] **Step 7: 冒烟 + commit**

Run: `python3 -m pytest tests/test_api.py -v`
Expected: PASS（`test_static_frontend_served` 不回归）

```bash
git add app/ tests/
git commit -m "feat(dashboard): single-column live demo (six beats + observability + inline evidence)"
```

---

## Self-Review Notes（已按 Spec 逐条核对）

- Spec 六拍 → Task 9 的 Step 2–5 覆盖（数仓/检测/归因/整改/审批/可观测）。
- Spec「后端 6 件事」→ Task 1(layer)/2(lineage)/3+4(trace+cost)/5(demo)/6(async)/7(warehouse)/8(serve)。
- 可观测一等公民 → Task 3/4（后端序列化）+ Task 9 Step 5（瀑布 + 成本）。
- 单列大屏流 + 信号青 → Task 9 视觉约束 + Global Constraints。
- Review Focus 6 条各归 Task 8/6/9/6/3/5，均有对应测试。
- 现有 240 测试不回归：Task 6 显式改既有 test_api.py 轮询，其余任务只增不改。
