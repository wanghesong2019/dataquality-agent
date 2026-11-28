# CaseStore 四层防噪检索：架构设计（按优先级分期落地）

> 依据：面试拷问「案例积累到几十万条，怎么保证召回真相关而非表面相似噪声」的四层防噪回答。
> 定位：把案例检索从「31 条 curated 上的 BM25 + dense RRF」升级为「几十万条下仍命中真相关」的四层防噪架构。
> 分期：**一期 = 层3 补全 + 层2（检索质量直接提升）**；**二期 = 层1 / 层4（规模+效用层，只留接口）**。
> 与「自动执行二期」（回滚原语）**无关**，可独立推进——两者只通过「案例的验证/效用信号」这一个字段耦合。
> 修订 v3：吸收两轮外部评审共 8 点（dynamics 去冗余 / 噪声集抽屉原理 / 血缘分级回退 / 掩码与占位符 / 分桶+拒识阈值+无状态效用 / RRF 拒识改用原始 cosine / 掩码上下文敏感 / prefilter 输出 candidate_ids 索引级掩码），见文末「修订记录」。

## Intent & Why

上一版 `rag/retriever.py` 已经是「BM25 + dense 向量 → RRF」的真混合检索，在 31 条 curated 案例上 Recall@3=1.0 / MRR≈0.95。但面试被追问「几十万条案例里，报错文案高度模板化，怎么保证召回的是根因相同的历史案例，而不是表面相似噪声」时，这套检索**没有防噪能力**：

1. **query 是裸文本** `f"{type} {table} {column}"`（`agents/diagnose.py:250`），丢掉了检测层已产出的结构化 Evidence 信号（`metric_value` / `expected_range` / `evidence.query`）。
2. **无预过滤**：纯文本相似，会召回「同表同列但不同断言类型」「同症状文案但根因机制不同」的噪声。
3. **无变量掩码**：向量/BM25 会过拟合到具体表名、列名、日期、业务 ID。
4. **无效用/因果信号**：历史案例「修没修好、被没被驳回」完全没进排序。

四层防噪回答正是补这四点。但四层现状差异极大：层3 已做一半（混合检索）、层2 数据现成（案例已有 type/table/column/root_cause）、层1/层4 是「规模层」（在 31 条上硬做会被拷问「为什么」）。所以**按优先级推进，而非一锅端**。

## Goals

1. **层3 补全（P0）**：检索 query 从裸文本升级为**结构化 CaseQuery**（type + table + column + L0/L1 确定性探针特征），并加**变量掩码**（全 schema 表列名 + 日期 + 长数字 ID → 自然词占位符），防止过拟合到业务名词。
2. **层3 分桶（P0）**：`probe_features` 的连续数值语义分桶（`deviation_level: mild|moderate|extreme`、`trend: drop|spike`），保证 BM25/向量可稳定匹配。
3. **层2 硬属性预过滤（P0）**：`type` 等价类 + `dynamics` 形态两道**硬过滤**；血缘拓扑做 **min_candidates=k 分级回退**（邻域 → 同层 → 全局），并在 `CaseHit.filtered_by` 记录实际生效层级。
4. **拒识阈值（P0）**：`search(query, k, min_score)` 低于阈值返回空 → 触发零样本第一性原理兜底；评测加「OOD 全新故障的误召回率」。
5. **层1 接口（P1）**：指纹归一化 / Canonical Case 折叠的**接口**（签名函数），31 条时不折叠、只留 `fold_cases` 恒等实现。
6. **层4 接口（P1）**：因果一致性校验 + 修复效用加权的**接口**，效用字段在案例写入时固化（`verified_resolved`/`rejected_count`），`case_utility(case)` 无状态纯函数；二期自动执行落地后自然接「生产执行成功率」。
7. **噪声放大评测**：构造「真相关 + 大规模合成噪声」的评测集，测四层在噪声比例 10×/100×/1000× 下的召回鲁棒性（一期实测：`P@K` 提升、OOD FPR 拒识、`Hit@K` 不降于裸；绝对 `Hit@K` 在同型同层表面相似噪声下从 1.0 掉到 0.7，需二期层4 效用/因果 + 更丰富 probe 特征才能拉回）。

## Non-goals / Anti-goals

- 一期**不**做层1 的 canonical 折叠、层4 的因果反证/效用加权的**完整实现**（只留接口）——它们是规模层，31 条上硬做是「为四层而四层」。
- **不**引入向量数据库（pgvector/Milvus）——demo 仍是暴力 cosine，几十万条的性能问题在文档里诚实标注，不现在解决（与「自动执行二期」的 PG 落地可共用 pgvector，届时再接）。
- **不**做 SQL 方言翻译层；「SQL 逻辑结构特征」（层3 的第三字段）依赖 sqlglot，与 ROADMAP 的 SafeSQL hardening 同一接缝，一期只留接口，不重复引入。
- **不**伪造多窗口时序数据——`dynamics=erosion` 需要检测层产多窗口基线（v0.4.0 声明式 L1），一期诚实标缺，不硬凑。
- **不**把 LogHub 等系统日志基准当主测试集——语义错位，仅作可选的跨域泛化验证。

## 测试数据策略（调研结论）

**核心结论：数据质量异常没有「异常→根因→整改」三元组的公开基准，业界标准做法是「注入错误 + 评测」。**

| 类别 | 代表 | 与 DQAgent 语义 | 结论 |
|---|---|---|---|
| IT 运维 / 时间序列 RCA | Exathlon（VLDB'21）、SHAD、LEMMA-RCA | 错位（集群指标/微服务/水处理，非数仓数据质量） | 不作主测试集 |
| 错误检测/清洗（注入错误） | `calgo-lab/error-paper`（JDIQ「Towards Realistic Error Models for Tabular Data」）、REIN benchmark | **一致**（往真实数据集注入错误评测检测/修复） | **学术背书，正是 injector 路线** |
| 日志异常检测 | LogHub / LogPAI（HDFS/BGL/Hadoop） | 错位（系统日志序列，非数据质量） | 仅可选跨域泛化 |

**关键洞见**（来自 error-model 论文）：错误注入机制会反转算法排名——「MCAR 随机注入」vs「data-dependent 混合注入」结论相反。因此噪声放大评测必须**区分两种噪声**：
- **随机噪声**：随机组合（table × column × type × 模板），测「无关项」抗干扰。
- **表面相似噪声**：同表同列不同 type / 同 type 不同表 / 同根因文案不同表——测「最像的难负样本」。

**落地**：主测试集 = `injector` 生成的 ground-truth 案例（正样本）+ `generate_noise_cases` 合成噪声（负样本），比例拉到 10×/100×/1000×。LogHub 留作「跨域泛化」的补充验证（后续可选）。

## 架构设计

### 层3 补全：结构化 Query + 变量掩码 + 分桶 + 多字段匹配（P0）

**3.1 结构化 Query 对象**（新 `rag/query.py`，或并入 `models.py`）：

```python
class CaseQuery(BaseModel):
    text: str = ""                          # 自由文本 query（LLM 写 / fallback 由 type+table+column 拼）
    anomaly_type: str = ""                  # 断言类型，硬约束（duplicate/orphan/null_rate/...）
    table: str = ""
    column: str | None = None
    probe_features: dict[str, str] = Field(default_factory=dict)  # L0/L1 确定性探针特征（已分桶，见 3.3）
    dynamics: str = ""                      # cliff / erosion / snapshot（由证据偏离形态派生，见下）
```

`probe_features` 与 `dynamics` 从 `Anomaly` **确定性构造**（不靠 LLM），对齐「确定性优先」：
- `probe_features` 来源：`Anomaly.metric_value` / `expected_range` / `evidence.query` / `evidence.expected` / `evidence.actual`，数值先分桶（3.3）。
- `dynamics` 来源：见下。

**`dynamics` 派生（唯一真相源 `rag/prefilter.py::derive_dynamics`）——不是 `type` 查表**，而是从异常的证据偏离形态派生，与 `type`（断言类型）正交：

| 值 | 含义 | 派生来源 | 现状 |
|---|---|---|---|
| `cliff` | 单窗口 vs 基线的突变偏离 | L1 检测器（volume spike / freshness 落后 / distribution shift）的 `metric_value` vs `expected_range` | 一期可产 |
| `snapshot` | 无时序基线的约束/格式校验失败 | L0 规则（duplicate / orphan / value_range / schema_drift 等） | 一期可产 |
| `erosion` | 多窗口缓慢漂移 | 需多窗口基线 | **诚实边界：当前检测层不产出，随 v0.4.0 声明式 L1 落地接入** |

> 去冗余说明：`dynamics` 与 `type` 正交——同一 `null_rate` 在生产里既可能是 `cliff`（上游 ETL 挂掉）也可能是 `erosion`（兼容性漂移）。**一期诚实边界**：当前 L0 无时序、L1 单点，`dynamics` 近似由检测层族决定（L0→snapshot、L1→cliff），所以这道过滤一期近乎平凡；`erosion` 落地后它才成为真正正交的硬过滤。这不是查表冗余，而是「维度先就位、数据随 L1 增强到位」。

**3.2 变量掩码**（新 `rag/mask.py`）：

```python
def mask_tokens(text: str, all_tables: set[str], all_columns: set[str]) -> str:
    """把 schema 里的所有表名/列名（长度降序正则匹配，防部分匹配）、日期（YYYY-MM-DD/YYYYMMDD）、
    长数字 ID 替换成自然词占位符，在构建向量/BM25 索引前调用，防止过拟合到具体业务名词。
    占位符用自然英文词（target_table/ref_table/target_col/date_val），不用 <TABLE> 尖括号——
    尖括号会被稠密向量模型的 BPE 切碎成无意义子词，拉低语义相似度。"""
```

- 传入**全 schema** 的 `all_tables`/`all_columns`（不是只传当前表列），同步掩码 `evidence.query` / `root_cause` 里出现的上游维表名。
- **上下文敏感（防误杀通用词）**：只替换「带下划线/驼峰的专有列名」（`order_status`/`customer_unique_id`）、「被反引号/引号/表前缀包裹的标识符」（`` `status` ``/`orders.status`）、以及当前目标列 `q.column`；对 `id`/`type`/`status`/`state`/`date` 等单个通用英文词在自由文本中**不盲目替换**——否则 `"job status failed"` 会被毁容成 `"job target_col failed"`，反而破坏语义。
- 案例入库时、query 进来时各掩码一次，索引和检索两侧对齐同一套掩码。

**3.3 probe_features 分桶**：连续数值指标语义分桶后再进索引，否则 BM25 词项对不上（历史 `"2.8x"` vs 当前 `"3.2x"` 完全失配）。分桶规则确定性定义（如偏离倍数 `<2x`→mild、`2~5x`→moderate、`>5x`→extreme；方向 drop/spike）。

**3.4 多字段匹配**：把「单个 text」扩展为「text + probe_features」两字段（type/dynamics 走层2 过滤），各字段独立 BM25 + dense，RRF 多路加权。第三字段「SQL 逻辑结构特征」留接口（依赖 sqlglot，与 SafeSQL hardening 同一接缝）。

**3.5 Retriever 接口升级**（`rag/retriever.py`）：

```python
def search(self, query: CaseQuery | str, k: int = 3,
           candidate_ids: set[str] | None = None,
           min_raw_sim: float = 0.0) -> list[CaseHit]:
    # 兼容 str（内部包成 CaseQuery(text=...)）；返回带分层命中信息的 CaseHit。
    # candidate_ids：prefilter 命中的 id 集合，索引级布尔掩码，查询期不重编码/不重建 BM25。
    # min_raw_sim：OOD 拒识阈值，校验「原始 Dense Cosine 最大相似度」，不是 RRF 排名分——
    #   RRF 是纯排名融合，第 1 名分数恒定（与原始相似度量级无关），拿它做阈值截断会让 OOD 拒识失效。
```

```python
class CaseHit(BaseModel):
    id: str
    text: str
    type: str = ""
    root_cause: str = ""
    table: str = ""
    column: str | None = None
    score: float = 0.0
    filtered_by: str = ""   # 层2 实际生效的过滤层级（type_hard / lineage_neighbor / same_layer / global_fallback）
```

### 层2 硬属性预过滤（P0）

**新 `rag/prefilter.py`**，在算相似度前用确定性规则砍搜索空间：

```python
def prefilter(cases: list[dict], q: CaseQuery, lineage, min_candidates: int = 3) -> tuple[set[str], str]:
    """返回 (candidate_ids, tier)。两道硬过滤 + 一道分级回退：
    1. 断言类型对齐（硬）：q.anomaly_type 命中 case.type 等价类，不匹配即剔除。
    2. 动力学形态对齐（硬）：q.dynamics == case.dynamics，不匹配即剔除。
    3. 血缘拓扑（分级回退，保底 min_candidates=k）：
       ① 同表 + 上下游血缘邻域；若命中 < min_candidates，放宽到 ② 同数仓分层（ODS/DWD/DWS/ADS）；
       仍不足再放宽到 ③ 全局（仅剩 type+dynamics 过滤）。
       返回实际生效层级 tier（lineage_neighbor / same_layer / global_fallback）。
    """
```

**为什么血缘是「回退」而非「硬过滤」**：跨表同构故障是真实存在的（`dwd_order` 出维表 JOIN 笛卡尔积膨胀，真相关案例可能在非血缘邻域的 `dwd_payment` 上犯了完全相同的 JOIN 膨胀错误）。硬截断会把这类「同构 SQL 踩过的坑」砍掉——这正是四层回答层3 自己宣称要召回的东西。type/dynamics 是语义硬约束（不匹配即无关），血缘是**召回优先的软层级**，不足 k 条就往外扩，同时把 tier 记进 `filtered_by` 供可观测/调试。

### 层1 指纹归一化 / Canonical 折叠（P1，只留接口）

**新 `rag/canonical.py`**：

```python
def canonical_key(case: dict) -> str:
    """标准故障模式签名 = (断言类型 + 异常形态 + 根因类别 + 修复 SQL AST 骨架)。"""
    # 一期：恒等返回 case["id"]（不折叠）；几十万条时替换为折叠实现。

def fold_cases(cases: list[dict]) -> list[dict]:
    """把同构案例折叠成 CanonicalCase + frequency。一期：恒等映射，不折叠。"""
    # 二期（规模层）：按 canonical_key 归并，保留频次，索引规模几十万 → 几千/上万。
```

理由：31 条上做折叠，索引规模没变化、还引入「频次」维护成本，是「为四层而四层」。留接口，规模到了再实现。

### 层4 因果一致性校验 + 修复效用加权（P1，只留接口）

**新 `rag/utility.py`**：

```python
def case_utility(case: dict) -> float:
    """效用分，无状态纯函数：读 case 里固化的 verified_resolved（沙箱复检 resolved 过）
    与 rejected_count（被人工驳回次数）。一期：resolved 过 +0.2、被驳回 -0.2、否则 0.0。
    二期自动执行落地后，case 写入侧追加 production_success_rate，这里直接读。"""
    # 关键：效用信号在「案例写入/飞轮回流」时固化进 case 字典，检索时不再传全量 recheck_history。

def explains(case: dict, probe_features: dict[str, str]) -> bool:
    """因果反证：历史案例的 root_cause 能否物理上解释当前 L1 探针抓到的全部证据。
    一期：恒等返回 True（不反证）；二期按 root_cause → 预期证据的规则映射实现。"""
```

理由：这两层的真信号（生产执行成功率、因果解释规则）依赖案例库长大 + 二期落地；一期只把「接口 + 一期已有的 resolved/decision 弱信号」接上，不硬造。

### 装配（`api/wiring.py` + `agents/tooling.py`）

- `build_cases_tool` 的 `cases_func` 改为：`anomaly` 确定性构造 `CaseQuery` → `prefilter` 得 `candidate_ids` → `search(query, k, candidate_ids, min_raw_sim)`（索引级布尔掩码 + 原始 cosine 拒识）→（`case_utility` 加权排序）。
- **掩码/索引一次性**：案例 `index()` 时一次性 `mask_tokens` + 缓存 dense 向量与 BM25 词频；查询期只对 query 掩码一次，prefilter → search 之间不重编码。
- thin 归因 `assemble_evidence` 的 query 从裸文本改为 `CaseQuery`（`agents/diagnose.py:250`）。
- cases 专职 agent 仍让 LLM 写自由文本 `text`，但 `type/table/column/dynamics/probe_features` 由 anomaly 确定性注入，LLM 只补「人类可读的额外线索」。

## 评测：噪声放大下的召回鲁棒性

**新 `rag/noise.py`（合成噪声生成器 + 合成数仓拓扑）**：

```python
def generate_noise_cases(schema, n: int, mode: str = "surface_similar") -> tuple[list[dict], LineageProvider]:
    """从 Olist schema + 按比例扩展的合成数仓表生成 n 条表面相似但不相关的负样本。
    返回 (噪声案例, 合成血缘 Provider)。

    —— 规模化 Schema 生成（避免抽屉原理）——
    噪声不挤在 Olist 的 9 张表上；按 10×/100×/1000× 比例同步生成跨业务域的虚拟多分层表
    （ods_*/dwd_*/dws_*/ads_*，如 ods_marketing_* / dwd_finance_* ...）+ 模拟血缘 DAG，
    让「跨业务域的无关表」在规模上真实存在——否则 3.1 万条噪声塞进 9 张表，抽屉原理会让
    每条正样本的 (table,column,type) 撞出几百条元数据全同的假负样本，层2 无法区分。

    —— 难负样本边界 ——
    mode="random"          —— 随机组合 (table × column × type × 模板)。
    mode="surface_similar" —— 难负样本：同表同列不同 type / 同 type 不同表 / 同根因文案不同表；
                             严格禁止与正样本 (table, column, type, dynamics, root_cause) 全同。
    """
```

**关键接口后果**：虚拟表没有真实血缘，`generate_noise_cases` 必须同时产出一个**合成血缘 Provider**（知道虚拟 DAG），评测 harness 用它替代真实 `LineageProvider`——这要求 `prefilter` 的 `lineage` 参数本来就是注入式（现状已满足，`LineageProvider.upstream` 是接口）。

**新 `scripts/run_noise_robustness_eval.py`**，扩展 `eval/retrieval.py` 的指标：

| 指标 | 含义 |
|---|---|
| Recall@K / MRR | 现有指标，不回归 |
| **Hit@K** | 真相关是否进入 top-K（噪声下更严格的召回） |
| **Precision@K** | top-K 里真相关占比（直接测「噪声有没有顶掉真相关」） |
| **OOD FPR** | 全新未知故障的误召回率：query 是案例库从未见过的异常，检索不应返回高置信噪声（验证 min_score 拒识） |

**噪声比例扫描**：把案例库从「31 条」放大到「31 真 + 310 / 3100 / 31000 噪声」（10×/100×/1000×），每个比例跑 Hit@K / Precision@K / Recall@K / OOD FPR，验证四层后**指标不随噪声比例塌**。两种噪声模式各跑一遍（对齐 error-model 论文 MCAR vs data-dependent 洞见）。

**验收门槛（一期实测）**：层2+层3 落地后，在 100× 表面相似噪声下 `Hit@3` 相比「无四层的裸 BM25+dense」**不降**（0.700 vs 0.700）、`P@3` **升**（0.367 vs 0.233）、OOD FPR **拒识**（1.0→0.0）。诚实边界：`Hit@3` 绝对值随噪声从 1.0（10×）掉到 0.7（100×/1000×），四层只保证**不降于裸、不提升**——因为同型同层表面相似噪声通过了 type/dynamics/血缘全部硬过滤，区分它需要二期层4 效用/因果 + 更丰富 probe 特征；「层2/层3 单独关掉」的消融未单独跑（脚本只做 裸 vs 四层 两档）。

## What's left to the builder

- 后端：`CaseQuery`/`CaseHit` 模型；`mask_tokens`（全 schema + 日期/长数字 ID + 自然词占位符 + 上下文敏感防误杀）；`prefilter`（type/dynamics 硬过滤 + 血缘分级回退 + tier 记录 + 返回 candidate_ids）+ `derive_dynamics`（证据派生，erosion 标缺）；`probe_features` 分桶；`retriever.search` 升级（CaseHit + candidate_ids 布尔掩码 + min_raw_sim 原始 cosine 拒识）；`canonical.py`/`utility.py` 接口（恒等/无状态弱信号，效用字段在案例写入侧固化）；`cases_func` 装配。
- 评测：`generate_noise_cases`（合成数仓拓扑 + 合成血缘 Provider + 难负样本边界）+ `run_noise_robustness_eval.py` + 指标扩展（Hit@K/Precision@K/OOD FPR）+ 噪声比例扫描。
- 测试：mask（全 schema/日期/长数字/部分匹配）、prefilter（type/dynamics 硬过滤 + 血缘回退三档 + tier）、derive_dynamics（cliff/snapshot/erosion 缺省）、分桶规则、CaseQuery 从 Anomaly 构造、search 兼容 str + min_score 拒识、噪声评测脚本。
- 文档：`agent-interview-guide.md` RAG 节把「四层」从吹成现状改成「一期已做层2+层3、层1/层4 留接口」的诚实口径；`rag-flywheel-governance.md` §5 标注哪些已落地。

## 修订记录（v2 → v3）

1. `dynamics` 由「type 静态查表」改为「证据偏离形态派生」，消除与 `type` 硬过滤的冗余；`erosion` 诚实标为 v0.4.0 缺口（不伪造多窗口数据）。
2. 噪声生成器按比例扩展合成多分层数仓表 + 模拟血缘 DAG + 合成血缘 Provider，避免抽屉原理假负样本；难负样本强制在 type/dynamics/root_cause 至少一维与正样本区分。
3. 血缘过滤由「硬过滤」改为「min_candidates=k 分级回退（邻域→同层→全局）」，tier 记入 `filtered_by`；type/dynamics 保持硬过滤。
4. `mask_tokens` 传全 schema 表列集合（长度降序）、掩码日期与长数字 ID、占位符改自然词（不用尖括号）。
5. `probe_features` 连续值语义分桶；`search` 加拒识阈值 + OOD FPR 评测；`case_utility(case)` 改无状态纯函数（效用字段写入时固化）。
6. OOD 拒识阈值改为校验「原始 Dense Cosine 最大相似度」（`min_raw_sim`），不用纯排名的 RRF 融合分——RRF 第 1 名分数恒定，会致 OOD 拒识失效。
7. `mask_tokens` 列名掩码加上下文约束：只替换专有列名（下划线/驼峰）、被反引号/引号/表前缀包裹的标识符、当前目标列；不盲杀 `id`/`type`/`status` 等通用英文词。
8. 案例 `index()` 时一次性掩码+缓存向量/BM25；`prefilter` 输出 `candidate_ids`，`search(..., candidate_ids)` 做索引级布尔掩码，查询期不重编码。
