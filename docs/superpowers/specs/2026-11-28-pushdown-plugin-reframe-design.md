# DQAgent 定位重构：下推插件 + 可回滚分级自动修复 + 沙箱复检

> 依据：外部交流的四问（a 拉取数仓是否可行 / b 克隆成本 / c 整改闭环与自动修复边界 / d 插件形态 vs 拉取）。
> 定位：把 DQAgent 从「拉取 + 自建引擎」的错觉里拉出来，明确为「下推插件（in-warehouse）」，并落地「可回滚性」分级作为自动修复的边界。
> 本篇取代 `2026-11-28-approve-recheck-design.md`（其 recheck 设计并入 §4）。

## Intent & Why

上一版 demo 给了人一个错误信号：`Warehouse.build()` 把 Olist 拉进本地 DuckDB、`clone_warehouse()` 克隆整库——这被读成「DQAgent 要复制一份生产数仓到自己引擎里跑」。真实数仓动辄百 TB，这个「拉取」模型既不成立（要复刻源引擎才跑得动）又贵（克隆一份天价）。

但架构其实没走错：`WarehouseAdapter` 四原语 `execute/list_tables/describe_table/row_count` 本质是**下推接口**——`execute(sql)` 的实现可以是「把 SQL 推到源引擎」（Postgres 适配器已是这么干的）。真正缺的是两件事：① 把「下推插件」这层窗户纸捅破、讲清楚；② 把「整改闭环」从「只提案」补到「分级自动修复」。

## Goals

1. **定位重述**：DQAgent = 下推插件，复用源数仓的存储/计算/权限，不复制数据、不复刻引擎。
2. **可回滚分级框架**：给整改方案加 `reversibility`（可回滚/有副作用可回滚/不可逆），作为「自动 vs 人工」的边界，替换「看风险等级拍脑袋」。
3. **沙箱复检（一期）**：在隔离沙箱上执行 fix_sql → 重跑检测 → 验证「方案真能修好且不引入新异常」。
4. **自动执行（二期，本设计只留接口）**：接入有回滚原语的生产数仓（PG 事务 / 湖仓快照）后，可回滚类方案自动执行 + 回滚。

## Non-goals / Anti-goals

- 一期**不**在生产库上自动执行任何修复（自动执行是二期）。
- 一期只做 DuckDB 沙箱（克隆兜底档）；生产回滚原语（PG 事务 / Iceberg 快照）只留 `sandbox_fn` 接口。
- 不实现各引擎 SQL 方言翻译层（薄适配器按需逐个加，不是一次全量）。

## Design

### 1. 架构定位：下推插件（Q1，主要是叙述 + 少量代码澄清）

- `WarehouseAdapter` 协议不变，仍是四原语下推接口。**代码上这就是下推，缺的是把它说清楚。**
- Demo 的 DuckDB 建仓/克隆，明确标注为「零依赖本地沙箱」（pull，仅为可本地演示）；`PostgresAdapter` 作为「下推实证」（execute 直接在源库执行）。
- 横向扩展（血缘补全/指标口径/成本管家）走同一套「下推 SQL + provider 接口」：血缘=`LineageProvider`（已有）、指标口径=声明式断言目录（已有）、成本=系统表/查询日志 SQL（二期）。

### 2. 可回滚分级框架（Q2 一期：分级，不执行）

给 `Remediation` 加一个维度，与 `risk_level` 正交：

```python
reversibility: str = "unknown"
# reversible            —— 可回滚、低副作用（分区重算、去重 INSERT/DELETE ... WHERE）
# reversible_side_effect—— 有副作用但可回滚（维表 UPDATE）
# irreversible          —— 不可逆（DROP/TRUNCATE/ALTER、影响下游）
```

判定走**确定性规则**（对齐 deterministic-first，不靠 LLM 猜）：

| action_type / SQL 特征 | reversibility |
|---|---|
| `DROP / TRUNCATE / ALTER` | `irreversible` |
| `UPDATE`（维表/生产表写） | `reversible_side_effect` |
| `INSERT/DELETE ... WHERE`（幂等、分区可重算） | `reversible` |
| `ticket`（数据丢失，需上游重跑） | `irreversible` |

映射到执行策略（**一期只标注，二期才执行**）：

| reversibility | 执行策略 |
|---|---|
| `reversible` | 沙箱验证通过 → **自动执行**（二期） |
| `reversible_side_effect` | **自动执行 + 自动回滚**（快照，二期） |
| `irreversible` | **永远人工审批** |

一句话边界：**自动化的边界不取决于「能不能修」，取决于「修错了能不能安全回滚」——而「能不能回滚」由底层回滚原语（ACID 事务 / 表格式快照）物理保证。**

### 3. 沙箱复检（一期，`recheck` 图节点）

流程：`inspect → diagnose → remediate → approve → recheck → report`。

**复检沙箱是「部分抽取」，不是「全仓克隆」**——只拉异常 blast radius 涉及的表，成本 O(异常涉及的表) 而非 O(仓大小)。

闭包注入 `sandbox_fn(tables: set[str]) -> WarehouseAdapter`，**回滚原语三分档**（接口不变，按底层能力分层）：

| 档 | 回滚原语 | 沙箱怎么建 | 代表 |
|---|---|---|---|
| ① 事务 | ACID 事务 | `BEGIN → 执行 → 复检 → COMMIT/ROLLBACK`，事务即沙箱，零克隆 | PostgreSQL |
| ② 快照 | 表格式时间旅行 | temp schema / 快照，零数据搬运（元数据级） | Iceberg / Delta / Hudi |
| ③ 克隆 | 无回滚原语 | 全仓/部分克隆兜底（demo DuckDB 即此档） | 旧 Hive |

节点逻辑：

1. 筛「要验证的方案」：`action_type == "fix_sql"` 且（低/中危自动，或高危已批准）。
2. 算「涉及的表」：每条异常的 `Evidence.lineage ∪ blast_radius ∪ {table}`（即它所在表 + 检测时用到的上下游表）。
3. `adapter = sandbox_fn(tables)` 拿到只含这几张表的隔离沙箱。
4. 逐条 fix_sql：`adapter.execute(sql)`，try/except 记 `applied`。
5. **定向复检**：只重跑涉及这些异常的那几个检测器（`DETECTORS` 按检测器隔离，缺表不报错），而非全量 `run_detection` → `after`。
6. 对比原 `state["anomalies"]` 按 `(type, table)` 是否还出现 → `resolved`。
7. 返回 `{"rechecks": [RecheckResult, ...]}`。

```python
class RecheckResult(BaseModel):
    anomaly_type: str
    table: str
    action: str          # fix_sql / ticket
    risk_level: str
    reversibility: str   # 新增，与 §2 对齐
    decision: str        # auto / approved / rejected / pending
    applied: bool
    resolved: bool       # 复检后异常是否消失
```

### 4. 前端呈现

加第 7 拍「复检」：数仓 → 检测 → 归因 → 整改 → 审批 → **复检** → 可观测。表格每条异常：方案 → 可回滚性 → 执行成功？→ 复检后是否消除（绿=消除/红=残留/灰=ticket 不可自动验证）。审批通过后自动落到「复检」拍。

### 5. 二期实现方向（PG 是可行路径，非「必须等湖仓」）

「自动执行」不要求等湖仓——**PG 的 ACID 事务就是最直接的回滚原语**，是二期第一落点（项目已有 `PostgresAdapter` + 集成测试，可直接接）。实现按三档引擎推进，但**不做烟囱式开发**：

- **搭仓**：三档引擎（事务 PG / 快照 Iceberg / 克隆 Hive）各加载一份 Olist；33-server 上在已有 PG 的 `docker-compose` 里续加容器（镜像走国内源）。
- **代码分层（高内聚低耦合）**：把「回滚原语」抽成一个接口（复用 `sandbox_fn` 语义 / 独立 `RollbackPrimitive` 协议），各引擎只实现「如何开沙箱 + 如何回滚」这两个动作；「执行 → 复检 → 提交/回滚」的自动执行编排逻辑只写一遍、三档共享。
- **不烟囱**：`reversibility` 分级、复检口径、审批链路复用一期成果，不因引擎不同复制整套逻辑；引擎差异只收敛在「回滚原语」这一个接缝上。

## What's left to the builder

- 后端：`Remediation.reversibility` 字段 + 确定性分级规则；`RecheckResult`；`make_recheck_node(sandbox_fn)`；`graph.py` 加边；`wiring.py` 装配 sandbox_fn；`prompts.py` 整改 prompt 加可回滚性语境。
- 前端：第 7 拍「复检」渲染 + 审批后导航。
- 测试：reversibility 分级规则；recheck 节点（apply/复检/空态/ticket 不可验证）。
- 文档：README/架构说明补「下推插件」定位（一期口头/注释级，正式 README 后置）。
