# 三级漏斗调度（版本2）设计

> 状态：待评审 ｜ 目标：把「三级漏斗短路」从「扁平全跑 + 事后打层标签」升级为真实的分层调度 + 短路 + L2 门控 + 采样 + 可观测，兑现简历里「能规则不统计、能统计不 LLM，前置拦截、严控 LLM 调用」的承诺。

## 1. 现状（要改的东西）

`detection/runner.py::run_detection` 核心循环（`runner.py:167-178`）：

```python
for name, det in dets.items():
    found = det.detect(adapter, ctx)   # 9 个检测器扁平、无条件、顺序全跑
    report.anomalies += found
```

- 9 个检测器 `l0_rules / l0_cross_table / l1_lineage / l1_freshness / l1_schema / l1_volume / l1_distribution / l2_semantic`。
- **无短路、无路由、无门控**：每层无条件全跑，`layer` 只是事后标签（供前端漏斗图分组）。
- L2 唯一门是 `semantic_model is None → 跳过`（`semantic.py:104`），不是「灰区唤醒」。

**粒度事实（决定短路落点）**：
- L0 是**列/表级确定性规则**（duplicate/orphan/null_rate/value_range/跨表一致性…，`rules.py`）。
- L1 是**表级统计基线**（固定 metrics：orders 行数、gmv、order_status 分布、review_score 分布、水位线、schema 快照）。
- L2 是**表级语义**（列画像喂 LLM 整表审，`semantic.py:107` 硬编码 dwd_orders/dwd_order_items）。

→ 因此「短路」当前只能落在**表级**（表级致命错误跳过该表的 L1/L2）；「列级短路」要等 L1/L2 列级化后才有对象，本期**不做、诚实标注**。

## 2. 版本2 目标机制

### 2.1 分层调度（L0 → L1 → L2 显式分阶段）

`run_detection` 按 `detector.name` 前缀 `l0_/l1_/l2_` 分桶，顺序执行三段，替代扁平遍历。三段之间传递「短路信息」。

### 2.2 表级短路（核心新增）：区分「表不存在」与「空表」

Pre-flight 归入 **L0 首位**（`l0_table_availability` 检测器），产出 `layer="l0"` 异常，与前端漏斗分组兼容：

- **表不存在（`describe_table` 为空）→ 绝对 fatal**：产 `table_missing` 异常，进 `ctx["fatal_tables"]`，抑制整表所有 L0/L1/L2。
- **空表（`COUNT(*)=0`）→ 区别处理**：产 `empty_table` 异常，支持表级 `allow_empty: bool=False` 白名单豁免；非豁免空表**跳过明细级 L0 断言（如 null_rate 除零）+ L2 LLM 画像（空表调 LLM 纯浪费 token）**，但**保留 L1 freshness/lineage_break**（由 empty_table 替代 volume 暴跌告警，不丢业务语义）。

短路逻辑：`l0_table_availability` 把 `fatal_tables`（表不存在）和 `empty_tables`（非豁免空表）写入 `ctx`，后续 L0 断言/L1/L2 读到就跳过。

### 2.3 L2 门控 + 采样下推 + schema_drift 高危阻断

- **门控① 显式配置高优表**：配置清单（表 → 跨列语义断言），当前内置 `dwd_orders`/`dwd_order_items`。
- **schema_drift 高危阻断**：`schema_drift` 保持 L1 不动；仅当其检出高危破坏性变更（期望列缺失/删除）时，将该表追加进 `ctx["skip_l2_tables"]`，阻断后续 L2 LLM 调用（避免拿损坏 schema 调 LLM）。新增列（ADD COLUMN）属低危，不阻断。
- **门控② L1 灰区唤醒（排后，预留接口）**：`ctx["grey_zone_tables"]: set[str]` 空集合预留，本期不实现灰区阈值，简历承诺已由「三层分桶 + 表级短路 + L2 白名单门控 + LIMIT 采样」完全兑现。
- **采样**：列画像（已有）+ 原始行 `LIMIT 30`（新补，替换 5 个 exemplar）。

### 2.4 可观测闭环

`DetectionReport.stats` 增记每层元数据，让前端漏斗图从「事后 UI 分组」变「真实调度统计」：
- `l0_fatal_tables`：被标记表级致命的表数。
- `l1_skipped_tables`：被短路的表数。
- `l2_triggered_reason`：L2 是被「显式配置」还是「灰区」唤醒，各几次。

## 3. 具体改造点（文件级）

| 文件 | 改动 |
|---|---|
| `detection/runner.py` | `run_detection` 分三段（L0→L1→L2）顺序执行；`DetectionReport.stats` 增短路/门控计数 |
| `detection/rules.py` | 新增 `check_table_availability`（L0 首位：`describe_table` 空 → table_missing；`COUNT(*)=0` → empty_table），写 `ctx["fatal_tables"]`/`ctx["empty_tables"]` |
| `detection/stats.py` | `detect_schema_drift` 高危变更（关键列缺失）时写 `ctx["skip_l2_tables"]`；L1 检测器读 `ctx["fatal_tables"]` 跳过致命表 |
| `detection/semantic.py` | `run_semantic_checks` 读 `ctx`（配置表清单 + fatal/empty/skip_l2 表 + LIMIT 30 采样），按门控触发 |
| `detection/base.py` | `Detector.detect(adapter, ctx)` 协议不变，ctx 增 `fatal_tables`/`empty_tables`/`skip_l2_tables`/`grey_zone_tables` 字段 |

## 4. 最小落地 vs 后续扩展（诚实边界）

**本期落地**（净增 ~100-150 行，351 测试全绿 + 5-8 新测试）：
1. `l0_table_availability` 检测器（表不存在/空表判定 + allow_empty 白名单）。
2. 分层调度（L0→L1→L2 显式三段 + ctx 短路字段传递）。
3. 表级短路（fatal_tables 抑制整表；empty_tables 跳过明细 L0 + L2、保留 L1 freshness/lineage）。
4. schema_drift 高危 → skip_l2_tables 阻断 L2。
5. L2 门控①（配置表白名单）+ LIMIT 30 采样。
6. 可观测（report.stats 记短路/门控计数）。

**本期不做、诚实标注**：
- **列级短路**：当前 L1/L2 是表级，无列级对象；等 L1 列级化后再做。
- **门控② L1 灰区唤醒**：`grey_zone_tables` 接口预留，阈值标定排后。

## 5. 验收口径

- **短路正确性**：注入 `schema_drift` / 空表异常，断言该表**没有** L1/L2 命中（被跳过），且 report.stats 里 `l1_skipped_tables` 正确计数。
- **不误伤**：健康表（无致命异常）的 L1/L2 照常跑，检测 F1 不因短路下降（对齐现有 351 tests 里的检测 F1=1.0 门禁）。
- **L2 门控**：`semantic_model=None` 时 L2 跳过（现有）；配置表 + 有 model 时 L2 只对配置表触发。
- **可观测**：report.stats 含短路/门控计数，前端漏斗图能读到。

## 6. 风险

- **短路误伤**：`fatal_tables` 定义过宽会把健康表的 L1 统计也短路掉（比如 schema 只坏一列但把整表短路）。需把「表级致命」收紧为「整表不可用」（表不存在/0行/schema 关键列类型全错），而非「单列 schema 漂移」。
- **灰区唤醒排后**：门控② 若不落地，简历「灰区唤醒」仍是半句空话；建议本期至少定义灰区阈值、留 `ctx` 接口，下期补 L1 灰区产出。
