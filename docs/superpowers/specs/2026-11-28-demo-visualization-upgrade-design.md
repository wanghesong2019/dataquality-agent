# Demo 可视化 + 组件化改造设计

> 依据：用户实机走了一遍 demo 后的反馈（血缘图、注入反馈、各页叙事、能否通用成组件）。
> 定位：把「数据 dump」升级成「有叙事、有结论、有前后关联」的可视化；同时把 Olist 硬编码的装配层拆开，为正式组件化留接口。

## Intent & Why

上一版把六拍闭环跑通了，但每拍只是把后端 state 倒进 HTML 表格：看数仓是表名列表、看检测是一堆卡片，看不出「这一步在干什么、为什么、下一步是什么」。用户要的是「一眼看懂」。

同时用户问「接其它数仓能不能复用这套可视化」——答案能，但当前 `Warehouse.build()`/`default_assertions`/`Lineage`/`DEMO_SPECS` 都是 Olist 硬编码，要拆。

## Goals

1. **血缘图（layered DAG）**：把「数仓全景」从列表升级成有向分层图——节点=表、边=上游→下游、同层同列（ODS→DWD→DIM→DWS→ADS 从左到右），一次表达「分层 + 血缘」；有异常的表高亮；留血缘 provider 接口。
2. **注入报告**：点「注入故障」后能看到「到底注入了什么」——5 类故障的明细（打进哪张表、影响多少行、一句话说明）。
3. **各页叙事**：检测/归因/整改/审批每页加「步骤叙事头」（做什么 + 大字结论），并把「异常→归因→整改」串起来。
4. **组件化接口（这轮只铺接口，不重写）**：抽血缘 provider 接口；serve 透传 `--assertions`；加 `--no-demo` 开关。完整多 adapter/DSN 支持后置。

## Non-goals / Anti-goals

- 不重写多 adapter serve（`--adapter`/`--dsn` 接 Postgres 本轮不做，接口后置）。
- 不引入前端构建/图库（保持纯静态无构建，血缘图 SVG 手绘）。
- 不改 `Warehouse.build()` 的 Olist 建表逻辑（demo 层保留）。
- 不引入真实血缘采集（dbt/OpenLineage 只留接口，不做实现）。

## Design

### 1. 血缘 provider 接口（服务血缘图升级 + 组件化）

- 新增 Protocol：`LineageProvider`（`all_edges() -> list[tuple[str,str]]`、`upstream(table)`、`downstream(table)`）。现有 `Lineage` 类已天然满足（实现这三个方法）。
- `build_warehouse_overview(adapter, lineage=None)` 增 `lineage` 参数（默认 `Lineage()`），用 `lineage.all_edges()` 取边。
- `/warehouse` 返回结构**不变**（`layers` + `edges`）——前端只认「节点+边」，将来换 dbt/OpenLineage provider 时**前端零改动**。

### 2. 血缘图（layered DAG，SVG 手绘）

- 布局：5 层从左到右各一列（flex），层内表纵向排；表节点 = 表名 + 行数。
- **同层同色**：每层一个颜色，表节点左缘色条 + 层名同色标识，一眼区分五层。
  - ODS `#93A1B1`（灰蓝）· DWD `#5B9BD5`（蓝）· DIM `#65B582`（绿）· DWS `#D0A04E`（琥珀）· ADS `#9575C9`（紫）
- 边：上游表 → 下游表，SVG `<path>` 贝塞尔曲线，从源节点右缘到目标节点左缘。
- 高亮：最近一次 patrol 的 `anomalies[].table` 命中的表节点加红点/红框（检测结果与数仓联动）。
- 实现：先渲染节点（HTML 块）→ 用 `getBoundingClientRect` 相对容器读坐标 → 画 SVG 边。30 节点/35 边规模，无需布局算法库。

### 3. 注入报告（b2）

- 后端 `/demo/inject` 返回明细（不只 `{"injected":5}`）：
  ```json
  {"status":"injected","injected":5,
   "faults":[{"type":"duplicate","table":"orders","rows":3,"desc":"3 行订单主键重复"},
             {"type":"join_fanout","table":"sellers","rows":2,"desc":"2 行卖家维度键重复（JOIN 膨胀根因）"},
             {"type":"orphan","table":"order_items","rows":20,"desc":"20 个商品被删，产生孤儿外键"},
             {"type":"null_rate","table":"orders","rows":500,"desc":"500 行送达日期置空，空值率越过 5%"},
             {"type":"value_range","table":"products","rows":3,"desc":"3 个商品重量改为负值"}]}
  ```
  明细来自 `Injector.run` 返回的 `GroundTruth.injections`（已有 type/table/root_cause/location）。
- 前端：注入后渲染「注入报告」面板，列出 5 类故障；并高亮数仓图里行数变化的表。

### 4. 各页叙事（b3）

每页加「叙事头」（标题 + 一句话 + 大字结论），并把三条链按索引对齐（graph 里 diagnose/remediate 均按 anomalies 顺序遍历，第 i 条一一对应）。

| 拍 | 大字结论 | 一句话叙事 |
|---|---|---|
| 检测 | 检出 N 条异常 | L0 规则 x · L1 统计 y · L2 语义 z —— 先确定性兜底，抓不到再统计，最后才问 LLM |
| 归因 | N 条异常已定位根因 | 确定性取证（血缘/表结构/相似案例）+ 单次 LLM 判定，每条带置信度 |
| 整改 | N 条方案 · M 条高危需审批 | 能确定性修的给 SQL，真相丢失的开工单，高危一律人工审批 |
| 审批 | M 条高危整改 | Agent 没有写库能力，高危修复只提案不执行，由你拍板 |

- 归因/整改卡片标注对应异常（`duplicate · orders`），点开能看到「这条异常的证据 → 归因 → 整改」全链。

## What's left to the builder

- 后端：`LineageProvider` Protocol + `build_warehouse_overview(lineage=)`；`/demo/inject` 返回 faults 明细；serve 透传 `--assertions`（build_runtime→inspect→run_detection 传 assertions_path）+ `--no-demo` 开关。
- 前端：`renderWarehouse` 改 layered DAG（节点+SVG 边+异常高亮）；注入报告面板；四个拍加叙事头 + 大字结论 + 异常↔归因↔整改 索引对齐标注。
