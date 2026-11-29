# 四层防噪检索 v4：概念澄清 + 层1/层4 补 MVP + 层3 接线（Gemini 评审修订）

> 状态：待评审 ｜ 前身：`2026-11-28-casestore-four-layer-design.md`（v3）
> 本版驱动：Gemini 第三轮评审的 5 个问题（含 4 个盲点）+ 一轮 DiagDBench 评测暴露的标签泄漏。

## 1. 背景与动机

v3 把四层（指纹折叠/预过滤/结构化查询/因果校验）搭了骨架，层2/层3 有实现、层1/层4 是恒等 stub。两件事逼出 v4：

1. **DiagDBench 评测暴露了架构级的标签泄漏**：`CaseQuery` 上有个 `root_causes: list[str]` 字段（v3 为适配 DiagDBench 多根因而加），语义上把「不可观测的根因（诊断结论）」和「可观测的断言类型」混为一谈。检索输入一旦携带根因，就重演了 eval 里的循环论证——而这本应被接口设计直接封死。
2. **四层有一半是空壳 + 层3 未接主链路**：面试官顺着「四层线上怎么串起来」一问就穿「设计大于实现」。

本版目标：**把「四层」从「有骨架」推进到「端到端真实闭环」，同时消除概念泄漏、把层间边界划清，让每个结论都能在面试中一句讲清出处与理由。**

## 2. 术语澄清（最核心的概念修复）

两个概念必须从命名上彻底分开：

| 概念 | 含义 | 举例 | 可观测性 | 归属 |
|---|---|---|---|---|
| `anomaly_type` | 检测器产出的**断言类型** | duplicate/orphan/null_rate/value_range/freshness | ✅ 可观测 | 查询输入 + 案例 |
| `root_cause` | 归因 Agent 产出的**诊断结论** | 脏数据注入/上游任务失败/schema变更 | ❌ 不可观测（是答案） | **仅**案例（历史记录）+ 评测 ground truth |

**硬规则（违反即否）**：检索查询 `CaseQuery` **不得**携带 `root_cause(s)`。查询只能携带可观测信号（`anomaly_type`/`table`/`column`/`probe_features`/`dynamics`/`text`）。

### 具体改动

- `query.py`：**删除** `CaseQuery.root_causes` 字段。
- `prefilter.py`：删掉 `_query_root_causes` 的 `root_causes` 分支、`_case_root_causes` 的 `root_causes` 分支，硬过滤收敛为**单值等价**：
  `case.type == q.anomaly_type` AND `_case_dynamics(case) == q.dynamics`。
- `cases.py`：案例保留 `root_cause`（单值字符串，诊断结论，供 eval/LLM 用）。DiagDBench 的 `root_causes`（多根因列表）只出现在**评测脚本**里当 ground truth，永不进 `prefilter` 过滤路径。

## 3. 各层设计（MVP 级，全部确定性，不引入新模型）

### 层1 指纹 / 规范化折叠（`canonical.py`，约 30 行）

动机：生产里上游一张表挂掉，会连续 7 天每天触发同一条告警；不折叠则 7 条几乎相同的案例把 Top-3 全占满。

- `normalize_table(table: str) -> str`：把日期后缀（`_20261129` / `_2026_11_29`）归一成 `<DATE>`，运行批次后缀（`_0`/`_1`）归一成 `<RUN>`。
- `canonical_key(case: dict) -> str`：返回签名 `f"{anomaly_type}|{normalize_table(table)}|{column}|{dynamics}|{probe_bucket}|{root_cause}"`。**入库时案例已含 `root_cause`（诊断结论），必须进签名**——否则「同症状不同根因」会被误合并覆盖（上月 `null_rate` 因上游 OOM、本月因字段类型变更，是同症状两条独立先例）。检索查询侧无 `root_cause`（§2 硬规则），与这里不冲突。
- `fold_cases(cases: list[dict]) -> list[dict]`：按 `canonical_key` 归组，每组留一条代表（保留最早 `id` + 合并 `text`），追加 `verified_count`（被折叠条数）与 `last_seen_ts`。**保护规则**：缺结构化定位字段（`table` 为空）的样本跳过折叠、视为独立非结构化文本——防 DiagDBench 等纯文本语料因结构化字段全空被坍缩成 1 条。
- 接线：`Retriever.index(cases, fold: bool = True)` **默认开启**折叠（四层开箱即完整；现有每类一条的案例库是恒等无损）。消融实验对比「有/无层1」与 DiagDBench LOO 评测时显式传 `fold=False`。

### 层2 预过滤（`prefilter.py`，语义不变 + 术语收敛）

保持现有「type 硬过滤 + dynamics 硬过滤 + 血缘分级回退（邻域→同层→全局，`min_candidates` 保底）」，只按 §2 收敛术语。

**两条边界声明（回应 Gemini 盲点四）**：
1. 血缘回退**只放宽空间范围**（邻域→同层→全局），**绝不放宽 type**——全局兜底捞的仍是「同 type、异表」的同类异常，这是刻意的（集群级共性故障跨表借鉴）。现有代码已是如此，保持。
2. **无同 type 案例时返回空**，不回退到跨 type 文本检索——空候选 + OOD 拒识 → 走零样本归因。返回空时 `prefilter` 以 tier=`no_type_match`（原 `type_hard` 更名）显式标记，`assemble_evidence` 据此 emit 审计标记 `abstained, reason=no_matching_anomaly_type`——与 OOD 阈值拒识（`min_raw_sim` 在 search 层返回空）区分，日志不混淆「无同类先例」与「相似度不足」。跨 type 语义召回留待层3 真 embedding 后作显式开关（`allow_cross_type=False` 默认关闭），不做静默兜底。

### 层3 结构化查询 + 掩码接线（`query.py`/`retriever.py`/`mask.py`）

- **掩码接进主链路**：`Retriever.__init__` 增可选参数 `mask_schema: dict | None = None`（`{"tables": set, "columns": set}`）。`index()` 对案例 `text` 掩码、`search()` 对 `query.text` 掩码（两侧一致），无 schema 则跳过（向后兼容）。掩码逻辑复用现成的 `mask_tokens`（已测试，含上下文敏感 + 自然词占位符）。
- **层间边界（回应 Gemini 盲点三）**：层3 文本**不再重复编码 `anomaly_type`**（层2 已硬过滤，候选集内 type 全同、无区分度）。`build_query` 的 `base` 从 `f"{type} {table} {column}"` 改为 `f"{table} {column}"`；保留 `table`/`column`（全局回退后仍有区分度）+ `deviation_level` 分桶 + 掩码后的变量。

### 层4 因果校验 + 效用重排（`utility.py`，约 40 行）

- `case_utility(case) -> float`：从「resolved +0.2 / rejected -0.2」扩展为
  `0.2·I(verified_resolved) + 0.1·log(1+verified_count) - 0.2·I(rejected_count>0) - time_decay`，
  仍是读 case 固化字段的纯函数（无状态，不引入外部依赖）。
- `causal_factor(case, query_table, lineage) -> float`：替换现 `explains` 恒等 True。若 `case.table` 与 `query_table` 同表、或 `case.table` 是 `query_table` 的**上游祖先**，返回 `1.0`；否则 `0.6`（弱惩罚，不归零——血缘不连通≠一定不相关，保留借鉴空间）。
- `tier_weight(filtered_by) -> float`：`lineage_neighbor=1.0`、`same_layer=0.85`、`global_fallback=0.7`、`type_hard=""=1.0`（回应盲点四：回退层级作为置信度衰减，不再只记戳）。
- `rerank(hits: list[CaseHit], q: CaseQuery, lineage) -> list[CaseHit]`：
  `final = hit.score × tier_weight(hit.filtered_by) × causal_factor(hit, q.table, lineage) × (1 + case_utility(doc))`，按 `final` 重排返回。
- 接线：`assemble_evidence` 在 `search` 之后调 `rerank`，再截取 `[:3]` 喂给 LLM。

## 4. 命名诚实性（回应 Gemini 盲点二）

- `retriever.py` 内部把 embedder 相似度字段叫 `dense`，与 `sparse(BM25)` 对举——当 `build_embedder` 走 `BagOfWordsEmbedder` 时它其实是**词汇级**相似度，称「dense」是误导。
- 改动：字段 `dense` 更名 `emb`，docstring 明写「RRF 融合 = `embedder` 余弦（BagOfWords=词汇级 / OpenAIEmbedder=BGE-M3 语义级，由 env `EMBEDDING_BASE_URL`/`EMBEDDING_MODEL` 决定）+ BM25 精确匹配」。不新增模型依赖，仅纠正表述。

## 5. 评测重设计（P2 阶段，验收用）

### 5.1 DiagDBench（真实语料，验层3 掩码 + OOD 拒识）

- **跨 Schema 泛化（验掩码）**：TPC-H + TPC-DS 建库，IMDB 当 query（Leave-One-Schema-Out）。对比「裸文本」vs「掩码后」的 P@K——掩码应抹平表名/列名词汇过拟合、跨 schema 不掉点。
- **Open-Set OOD 拒识（验 min_raw_sim）**：5,000 manual（17 类）建库，1,940 incident-guided（非 17 类真实事故）当 OOD query，测 `min_raw_sim` 的 FRR（ID 误拒）/ TRR（OOD 检出），画 Risk-Coverage。
- **诚实口径**：DiagDBench 只验层3 与 OOD，**不验层2**（无断言类型字段，喂根因=泄漏，结论已定）。

### 5.2 DQAgent 结构化合成基准（`noise.py`，验层2 硬过滤 + 血缘回退）

三类**高迷惑对抗噪声**（避免「规则造数据 + 规则硬过滤=100%」的玩具感）：
1. **同表异因**：同一 `dwd_order_detail` 历史上既有 `null_rate`（上游字段变更）又有 `freshness`（调度阻塞），文本/表名高度重合 → 验层2 type 硬过滤能否切掉同表噪声。
2. **同 type 跨血缘**：全仓 500 表同时爆发 `volume`（另一业务线上游挂）→ 验血缘「邻域→同层→全局」能否把同血缘链路的排前、不被全局高频噪声淹没。
3. **同 type 不同偏离量级**：`null_rate` 0.1%→0.3%（抖动噪声）vs 0.1%→45%（真断流）→ 验层3 `bucket_probe` 分桶排序区分度。
4. **连续重复告警（验层1 折叠）**：注入连续 N 天同一 `(type, table, column, root_cause)` 的重复告警，验证折叠后 Top-3 不被重复案例霸榜、根因多样性保留（同症状不同 root_cause 各自保留）。

### 5.3 分层指标（体现各层贡献，而非单看 P@K）

| 层 | 指标 | 定义 |
|---|---|---|
| 层2 剪枝 | 噪声剪枝率 NPR | 被 type/血缘硬过滤掉的无关噪声 / 注入总噪声 |
| 层2 不误杀 | Oracle Recall | 过滤后候选池仍含 ≥1 条真同根因案例的比例（应 =100%） |
| 层3 排序 | P@K 保留率 | 100× 噪声下 P@K / 0× 噪声下 P@K |
| 层3 区分度 | ΔMargin | Top-1 真相关 vs Top-1 假噪声的原始相似度差 |
| OOD 门控 | FRR / TRR | ID 误拒率（<5%）/ OOD 检出率 |

## 6. 诚实边界（仍然不做、且讲得出为什么）

- **不引入真语义 embedding 权重**（BGE-M3 需离线权重，环境受限）：保留 `OpenAIEmbedder` 接口，离线/在线有模型时一键切换；当前以 BoW-cosine 为确定性 fallback，面试如实说明。
- **不实现 L2 语义检测**（本就是 v0.4 的诚实边界，与本次无关）。
- **层4 不引入 LLM 重排**：坚持确定性规则（血缘因果 + 效用），重型 rerank 属滥用，与「确定性优先」哲学冲突。
- **DiagDBench 永不验层2**：领域错配（无断言类型），已定论。

## 7. 验收口径（诚实）

- **层2**：DQAgent 结构化噪声 100× 下，NPR > 90%，Oracle Recall = 100%，P@K 保留率 > 80%（裸检索同噪声下保留率 < 30%）。
- **层3**：掩码后跨 schema P@K ≥ 不掩码；同 type 不同偏离分桶后 ΔMargin > 0。
- **OOD**：ID FRR < 5%，OOD TRR 显著高于随机。
- **层1**：近重复案例（同签名）折叠后 `verified_count` 正确、Oracle Recall 不因折叠下降；同症状不同 `root_cause` 各自保留、不被合并覆盖。
- **层4**：`verified_resolved`/`verified_count` 高的案例重排后更靠前（单元级断言）。
- **回归**：现有 `tests/test_prefilter.py`、`tests/test_query.py`、`tests/test_retriever.py`、`tests/test_mask.py`、`tests/test_canonical_utility.py` 全绿（改签名处同步更新）。

## 8. 风险与权衡

- **删 `root_causes` 会破坏 DiagDBench 老 eval 脚本**（`eval_diagdbench.py` 第一版泄漏脚本）：直接废弃该脚本，以 `eval_diagdbench_honest.py` 为准。
- **掩码接进 index/search 增加构造面**：`Retriever` 多一个可选 `mask_schema`，默认 None 保持向后兼容，测试需覆盖「有/无 schema」两态。
- **层1 折叠改索引语义**：`index(fold=True)` 默认开启，靠「缺 `table` 则跳过折叠」的保护规则避免纯文本语料被误坍缩；消融与 DiagDBench LOO 评测显式传 `fold=False`。所有调用方需接受折叠后的 `verified_count` 字段。

## 9. 留给 builder 的自由

- 层1 签名里 `probe_bucket` 从 case 哪个字段取（`probe_features["deviation_level"]` 或独立字段），builder 定，但要进签名。
- `time_decay` 的具体函数形式（`1/(1+k·days)` 或指数衰减），builder 定，默认温和（不主导排序）。
- 层4 `causal_factor` 的惩罚系数（本版定 0.6）、`tier_weight` 三档（1.0/0.85/0.7），builder 按既定值实现即可，不自行改数。
