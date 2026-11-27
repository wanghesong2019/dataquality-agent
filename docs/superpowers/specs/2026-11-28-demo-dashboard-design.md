# DQAgent 现场可交互 Demo（dashboard + 演示编排）设计文档

> 依据：掘金作品展 12/10 截止，需「现场可交互 demo」完整展示 DQAgent 各项能力。
> 定位：把已经跑通的「巡检 → 归因 → 整改 → 审批」闭环，用一个**清新清晰**的前端 dashboard 演出来；**可观测（trace + 成本）是一等公民**，不是彩蛋。

## Intent & Why

掘金现场要的是「一眼看懂 DQAgent 在做什么、凭什么」。后端已经把整条链路的数据吐出来了（`/patrol/{run_id}` 的 state 里 anomalies/diagnoses/remediations/approvals/report 都在），缺的是一个把「判断皆有据」演出来的前端 + 三段后端接线（trace/成本、数仓全景、演示编排）。

**为什么现场可交互是 A（纯 live）**：用户拍板。真·交互最有说服力——评审点「触发巡检」，看它真跑 LangGraph + DeepSeek，逐拍出结果。风险是现场必须 DeepSeek key + 网络，用「预注入 demo 数据集开箱即断」做安全阀（见 Constraints）。

## Goals

1. 一键 `dqagent serve` 起服务 + 静态 dashboard。
2. dashboard 完整展示六拍：**数仓全景 → 检测 → 归因 → 整改 → 审批 → 可观测**，每拍可点开看**结构化证据**。
3. **可观测**：步骤级 trace 树（哪步最慢）+ 成本台账（多少 token/多少钱/几次 LLM 调用）作为独立视图认真做。
4. 演示编排：`重置(干净)` → `注入 5 类故障` → `触发巡检` → 逐拍展开 → `审批` → 报告，全程可现场点。

## Non-goals / Anti-goals

- 不做 replay/snapshot 回放模式（用户选 A，live 为主）。
- 不做三代多 Agent 拓扑切换（单图/Supervisor/thin 三套图并排演示）——那是面试/文档谈资，dashboard 只演当前 thin 闭环。
- 不做生产级部署（鉴权/多租户/HA）；不做大屏 3D/动效堆砌。
- **不虚标**：不做「实时流式单步进度」的 LangGraph streaming（stretch），先把「异步触发 + 轮询」做稳。
- 不重命名现有表/不破坏 240 测试（`Warehouse.build()` 行为向后兼容）。

## Constraints

- **引擎/数据**：DuckDB + 全量 Olist demo 数据集（`scripts/make_demo_data.py` 已策展，含 5 类注入故障）；demo 数据开箱即断，`触发巡检` 无 key 也能立刻有异常可看（安全阀）。
- **前端**：纯静态 HTML/CSS/JS（vanilla，无构建、无 npm），由 FastAPI 已有 `StaticFiles(static_dir=app/)` 挂载——现场零依赖、断网也能起。文件放 `app/`。
- **LLM**：DeepSeek（`DEEPSEEK_API_KEY`）；live 归因/整改/报告依赖它，无 key 时这些步骤报错要**在界面可读**（不是白屏）。
- **命名现状**：DWS 层表名是历史名 `daily_metrics`/`seller_metrics`/`category_metrics`/`payment_summary`（无 `dws_` 前缀），ODS 无前缀。分层归类按「前缀 + 白名单」识别，不重命名。

## Approaches

- **选定 A（纯 live）**：真触发 LangGraph。用户拍板，否决了 C（replay + live）。
- **被否 C（replay 保底 + live 加分）**：更稳但要多做一套 snapshot 录制/回放，且现场「不是真在跑」说服力弱。用户明确选 A。
- **被否 B（纯 replay）**：零依赖必成，但失去「现场点一下就真跑」的冲击力。

## Design

### 1. 演示流程（六拍剧本）

现场讲一遍完整闭环，每拍对应 dashboard 一个主视图，证据内联展开：

| # | 拍 | 内容 | 后端来源 |
|---|---|---|---|
| 1 | 数仓全景 | 五层 ODS→DWD→DIM→DWS→ADS 分层图 + 行数 + 血缘边 | `GET /warehouse`（新增） |
| 2 | 检测 | L0 规则→L1 统计→L2 语义 漏斗 + 异常卡片（每条带证据） | `/patrol/{run_id}` state.anomalies |
| 3 | 归因 | 薄 Agent 给根因 + 置信度 + 证据链 + RAG 相似案例 | state.diagnoses |
| 4 | 整改 | 分级方案（fix_sql/add_rule/ticket/alert）+ 风险红黄绿 | state.remediations |
| 5 | 审批 | 高危方案只提案不执行，现场「批准/拒绝」 | state + `POST /approve` |
| 6 | 可观测 | 步骤级 trace 树（瀑布）+ 成本台账 | state.trace + state.cost（新增序列化） |

**控制条**：`重置(干净)` → `注入 5 类故障` → `触发巡检` → 状态灯（running / awaiting_approval / completed）。

### 2. 后端新增（倒退出的功能）

1. **`dqagent serve` CLI 命令**：包一层 `scripts/run_api.py`（build_runtime → create_app(static_dir=app/) → uvicorn），可选 `--no-scheduler`。CLI 现有 init/detect/run/eval，加 `serve`。
2. **trace + 成本序列化**：`PatrolRuntime` 持有 `LLMAdapter` 的 `tracer` + `cost_ledger`（现在 wiring.py 里建了就丢，graph 节点经闭包用、state 不落）。`/patrol/{run_id}` 响应增 `trace`（Span 树转 JSON：name/duration/tokens/cost/children）与 `cost`（total_tokens/total_cost/llm_calls + `summary_by_name` 按节点聚合）。Span 有 parent/children 指针，序列化时去环转树。
3. **`GET /warehouse`**：按层归类列出 30 张表 + `row_count` + 血缘边。`Lineage._BUILD_LINEAGE` 目前只到 ODS→DWD→DWS 且缺 dim_*/ads_*，需补全五层边（`dwd_*→dim_*`、`daily_metrics→ads_gmv_daily_board` 等）。
4. **演示编排端点**：`POST /demo/reset`（重建干净数仓，无注入）、`POST /demo/inject`（`Injector.run(conn, 5 specs)` 现场注入）。一个 `DemoController` 持有 warehouse conn + injector。
5. **异步触发 + 轮询**：`POST /patrol` 改为后台线程跑图、立即返回 run_id + status=running；前端轮询 `/patrol/{run_id}` 到 `awaiting_approval`（此时 anomalies/diagnoses/remediations 已可看）或 `completed`。避免 1~3 分钟同步 HTTP 卡死。
6. **检测层标注**：给 Anomaly 打 `layer`（L0/L1/L2，按 type 派生或 detector 侧标注），供「检测」拍的漏斗图分组。

### 3. 前端设计（清新清晰）

**subject 定位**：数据质量巡检台——「测量仪表 + 实验记录」的美学，不是通用 SaaS 后台。观众是数据工程师，他们要看的是**每个结论背后那条 SQL 证据**和**每一步花了多少 token**。

**Token 系统**：

| 维度 | 决策 |
|---|---|
| 背景 | `--paper` 冷调纸白 `#F6F8FA`（非奶油黄）；`--surface` 纯白 `#FFFFFF` |
| 主文字 | `--ink` 深冷板岩 `#1B2733`；`--muted` `#5B6B7C` |
| 分隔 | `--line` 发丝线 `#E3E8EE`（层次靠细线+对齐，不靠圆角卡片+阴影） |
| 强调 | `--accent` 信号青 `#0E9AA7`（唯一强调色，只给「当前拍 + 主按钮」） |
| 语义 | 高危 `#C0392B` / 中危 `#B9770E` / 低危 `#1E8E5A`（只表示风险，不装饰） |
| 字体 | UI 用系统无衬线（含 PingFang SC / Microsoft YaHei）；**数据/SQL/数值/confidence/token 用等宽**（SF Mono / JetBrains Mono / Cascadia / Consolas）——「系统测到的」与「系统推断的」一眼可分 |
| 字阶 | 页题 20/500；拍题 15/600；正文 13/1.6；数据 12.5 等宽；**无全大写眉题、无 em-dash 标签、无 '·' 连接串** |

**布局**：单列大屏流——一次只看一拍，全宽聚焦；证据内联展开（不设常驻右侧栏）。

```
┌──────────────────────────────────────────────────────────────┐
│ DQAgent · 数据质量巡检        [重置] [注入故障] [触发巡检] ●状态 │  顶栏
├──────────────────────────────────────────────────────────────┤
│ ①数仓  ②检测  ③归因  ④整改  ⑤审批  ⑥可观测                    │  拍轨（可点/可自动前进）
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  主舞台（当前拍，全宽）                                         │
│  · 五层分层图 / 漏斗 / 异常卡 / 归因 / 整改 / 审批 / 可观测      │
│  · 点开异常卡 → 内联展开证据：SQL（等宽）/ 命中行 / 期望vs实际 /  │
│    血缘 / 影响面                                               │
│                                                              │
├──────────────────────────────────────────────────────────────┤
│  底栏：成本台账 · 总 token / 总成本 / LLM 调用次数              │
└──────────────────────────────────────────────────────────────┘
```

**可观测视图（第 6 拍，重点做）**：
- **trace 瀑布**：节点（inspect/diagnose/remediate/approve/report）为根，其下 llm/工具/检索为子，缩进 + 时长比例条 + token + 成本；一眼看出「哪步最慢/最费」。
- **成本台账**：总 token / 总成本 / LLM 调用次数三个大数字 + 按节点聚合的明细表（`summary_by_name`）。

**原则**（写进前端自检）：
1. 证据是一等公民——任何结论都能点开看到 SQL + 命中行 + 期望 vs 实际，不留「无出处」的判定。
2. 一个强调色、只干一件事；severity 色只表风险。
3. 数据永远等宽、叙述永远无衬线，边界始终可见。
4. 层次靠发丝线 + 左对齐，不靠圆角卡片 + 同一阴影。
5. 动效克制：只响应点击（展开证据、切换拍），页面加载一次编排式揭示，不撒渐入。

### 4. 错误/空态（现场不翻车）

- 无 `DEEPSEEK_API_KEY`：`触发巡检` 前就检测并在顶栏给出可读提示（「未配置 LLM key，检测层可跑、归因/整改需 key」），不白屏。
- live 中途 LLM 报错：异常卡片标「归因失败 + 原因」，不整页崩。
- 空态（干净数仓 `检测` 得 0 异常）：显示「无异常」，作为「注入前」的对照画面（有叙事价值）。

## What's left to the builder

- 后端：`serve` 命令、trace/cost 序列化（Span 去环转树）、`/warehouse` 端点 + `Lineage` 五层补全、`/demo/reset`+`/demo/inject`、异步触发 + 轮询、Anomaly `layer` 标注。
- 前端：`app/` 下静态页（顶栏/拍轨/主舞台/证据检查器/底栏），六拍视图 + 可观测视图，按 Token 系统与原则实现。
- 测试：trace 序列化、/warehouse 分层、demo reset/inject 幂等、serve 冒烟；现有 240 测试不回归。
