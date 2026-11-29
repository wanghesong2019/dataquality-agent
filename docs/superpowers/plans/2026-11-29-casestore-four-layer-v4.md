# 四层防噪检索 v4 实施计划（术语收敛 + 层1/层4 MVP + 层3 接线）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把「四层防噪检索」从「有骨架、一半空壳、层3 未接线」推进到端到端真实闭环，同时消除 `root_causes` 概念泄漏、划清层间边界、纠正 BoW 冒充 dense 的表述。

**Architecture:** 纯确定性改动，不引入新模型依赖。术语层（`anomaly_type` vs `root_cause`）先切干净，再补层1 折叠 / 层4 重排两个 MVP，最后接进 index/search 主链路。

**Tech Stack:** Python 3.11、pydantic、pytest；纯函数 + 现有 `mask_tokens`/`build_embedder` 复用。

**Spec:** `docs/superpowers/specs/2026-11-29-casestore-four-layer-v4.md`

## Global Constraints

- 检索查询 `CaseQuery` **不得**携带 `root_cause(s)`（根因是不可观测的答案）。
- 层2 血缘回退只放宽空间、绝不放宽 `anomaly_type`；无同 type → 返回空（`no_type_match`），不跨 type 文本兜底。
- 层1 折叠默认开启 `index(fold=True)`；缺 `table` 结构化字段的样本跳过折叠。
- `canonical_key` 必须含 `|root_cause`（同症状不同根因不得合并）。
- 命名诚实：retriever 内 `dense` → `emb`，docstring 写明 BagOfWords=词汇级 / OpenAIEmbedder=语义级。
- 所有新代码遵循 TDD（先写失败测试、看它失败、再实现）；现有 325 tests 全绿。

## Review Focus

1. **`mask_schema=None` 向后兼容**：不传 schema 时 `index`/`search` 不掩码、不 crash。
2. **折叠保护规则**：`table` 为空的纯文本样本（如 DiagDBench）不被空字段坍缩。
3. **`canonical_key` 缺 `root_cause`**：案例无 `root_cause` 字段时签名用空串、不 crash。
4. **`causal_factor` 血缘异常**：`lineage.upstream` 抛异常/返回 None 时优雅降级（不惩罚、不 crash）。
5. **`rerank` 遇 `filtered_by=""`**：裸检索（无 prefilter）时 `tier_weight` 取默认 1.0，不 KeyError。
6. **abstention 与 OOD 拒识区分**：`no_type_match`（无同类先例）≠ `min_raw_sim` 拒识（相似度不足），日志可区分。

---

### Task 1: 术语收敛——删 `root_causes`、prefilter 单值等价、`no_type_match` 更名

**Files:**
- Modify: `src/dataquality_agent/rag/query.py`（`CaseQuery` 删 `root_causes` 字段）
- Modify: `src/dataquality_agent/rag/prefilter.py`（删 `_query_root_causes`/`_case_root_causes`，硬过滤改 `case.type == q.anomaly_type`，空分支 `"type_hard"`→`"no_type_match"`）
- Test: `tests/test_query.py`、`tests/test_prefilter.py`

**Interfaces:**
- Produces: `CaseQuery`（无 `root_causes`）；`prefilter(cases, q, lineage, min_candidates=3) -> (set[str], str)`，空候选 tier=`no_type_match`。

- [ ] **Step 1: 写失败测试** — `tests/test_query.py` 加 `test_casequery_has_no_root_causes_field`：断言 `CaseQuery.model_fields` 不含 `"root_causes"`，且 `CaseQuery(text="x", anomaly_type="duplicate")` 合法；`tests/test_prefilter.py` 把 `test_prefilter_root_cause_set_intersection` 替换为 `test_prefilter_type_equality`（`case.type == q.anomaly_type` 才命中，`type="A + B"` 不被 `anomaly_type="A"` 命中）+ `test_prefilter_no_type_match_tier`（无同 type 返回 `(set(), "no_type_match")`）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_query.py tests/test_prefilter.py -q`，预期 FAIL（`root_causes` 仍存在 / `type_hard` 未更名 / 集合交集仍在）。

- [ ] **Step 3: 实现**：`query.py` 删字段；`prefilter.py` 删两个 helper，硬过滤改为 `if c.get("type") == q.anomaly_type and _case_dynamics(c) == q.dynamics`，空分支返回 `set(), "no_type_match"`。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_query.py tests/test_prefilter.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/rag/query.py src/dataquality_agent/rag/prefilter.py tests/test_query.py tests/test_prefilter.py && git commit -m "refactor(rag): remove root_causes from CaseQuery; prefilter matches type equality"`

### Task 2: 层3 掩码接线 + build_query 去 type + 命名 dense→emb

**Files:**
- Modify: `src/dataquality_agent/rag/retriever.py`（`__init__` 增 `mask_schema`、`index`/`search` 掩码、`dense`→`emb`）
- Modify: `src/dataquality_agent/rag/query.py`（`build_query` 的 `base` 去 `anomaly.type`）
- Test: `tests/test_retriever.py`、`tests/test_query.py`

**Interfaces:**
- Consumes: `mask_tokens(text, all_tables, all_columns, target_column=None)`（`rag/mask.py`）。
- Produces: `Retriever(embedder, rrf_k=60, bm25_k1=1.5, bm25_b=0.75, mask_schema=None)`；`build_query` 的 `text` 不再含 `anomaly.type`。

- [ ] **Step 1: 写失败测试** — `tests/test_retriever.py` 加 `test_mask_schema_masks_index_and_query`（带 `mask_schema={"tables":{"orders"}, "columns":{"order_id"}}`，索引含 `orders.order_id` 案例、query 含同词，掩码后 `target_table.target_col` 命中；不带 schema 则不掩码）；`tests/test_query.py` 加 `test_build_query_text_omits_type`（`build_query(anomaly).text` 不含 `anomaly.type`）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_retriever.py tests/test_query.py -q`，预期 FAIL。

- [ ] **Step 3: 实现**：`retriever.py` 增 `mask_schema` 参数，`index`/`search` 里若 `mask_schema` 非空则对 `text` 调 `mask_tokens`；把 `dense` 字段/变量更名 `emb`，docstring 改「embedder 余弦（BagOfWords=词汇级 / OpenAIEmbedder=语义级）」。`query.py` 的 `base = f"{anomaly.table} {anomaly.column or ''}".strip()`。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_retriever.py tests/test_query.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/rag/retriever.py src/dataquality_agent/rag/query.py tests/test_retriever.py tests/test_query.py && git commit -m "feat(rag): wire mask_tokens into retriever; drop type from query text; honest naming"`

### Task 3: 层1 折叠 MVP（canonical.py）

**Files:**
- Modify: `src/dataquality_agent/rag/canonical.py`（`normalize_table`/`canonical_key`/`fold_cases` 从恒等改为真实现）
- Test: `tests/test_canonical_utility.py`（或新增 `tests/test_canonical.py`）

**Interfaces:**
- Produces: `normalize_table(table: str) -> str`；`canonical_key(case: dict) -> str`（含 `|root_cause`）；`fold_cases(cases: list[dict]) -> list[dict]`（每项带 `verified_count`/`last_seen_ts`，缺 `table` 跳过折叠）。

- [ ] **Step 1: 写失败测试** — `test_fold_collapses_same_signature`（两条同 `type/table/column/dynamics/root_cause`、不同 id/日期表名 → 折成 1 条 `verified_count=2`）；`test_fold_keeps_different_root_cause`（同症状不同 `root_cause` → 2 条）；`test_fold_skips_no_table`（`table` 缺失的样本不折叠）；`test_normalize_table_strips_date`（`orders_20261129` → `orders_<DATE>`）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_canonical_utility.py -q`，预期 FAIL（恒等实现不折叠）。

- [ ] **Step 3: 实现**：按 spec §3 层1 写 `normalize_table`（日期/运行后缀归一）、`canonical_key`（六段签名含 `|root_cause`）、`fold_cases`（归组 + 保护规则 + `verified_count`/`last_seen_ts`）。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_canonical_utility.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/rag/canonical.py tests/test_canonical_utility.py && git commit -m "feat(rag): layer-1 canonical folding with root_cause in signature"`

### Task 4: 层4 重排 MVP（utility.py）

**Files:**
- Modify: `src/dataquality_agent/rag/utility.py`（`case_utility` 扩展、`causal_factor`、`tier_weight`、`rerank`；`explains` 删除或改签名为 `causal_factor`）
- Test: `tests/test_canonical_utility.py`

**Interfaces:**
- Consumes: `CaseHit`（`rag/query.py`，含 `.score`/`.filtered_by`）；`lineage.upstream(table)`。
- Produces: `case_utility(case) -> float`；`causal_factor(case, query_table, lineage) -> float`（同表/上游=1.0，否则 0.6）；`tier_weight(filtered_by) -> float`（`lineage_neighbor`=1.0/`same_layer`=0.85/`global_fallback`=0.7/`""`=1.0）；`rerank(hits, q, lineage) -> list[CaseHit]`。

- [ ] **Step 1: 写失败测试** — `test_case_utility_counts_verified`（`verified_count` 进效用分）；`test_causal_factor_upstream_is_one`（case 表是 query 上游 → 1.0）、`test_causal_factor_unrelated_is_penalized`（孤岛表 → 0.6）、`test_causal_factor_lineage_error_graceful`（`lineage.upstream` 抛异常 → 不 crash）；`test_tier_weight_map`（三档 + 空）；`test_rerank_bumps_verified_resolved`（`verified_resolved` 高的案例重排后更靠前）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_canonical_utility.py -q`，预期 FAIL（`rerank`/`causal_factor`/`tier_weight` 不存在）。

- [ ] **Step 3: 实现**：按 spec §3 层4 写四个纯函数；`case_utility` 读 `verified_resolved`/`rejected_count`/`verified_count`；`causal_factor` 用 `_upstream` 防御异常；`rerank` 用 `final = score × tier_weight × causal_factor × (1+utility)` 排序。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_canonical_utility.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/rag/utility.py tests/test_canonical_utility.py && git commit -m "feat(rag): layer-4 causal guard + utility rerank MVP"`

### Task 5: 接线——index 折叠 + assemble_evidence 重排 + abstention 标记

**Files:**
- Modify: `src/dataquality_agent/rag/retriever.py`（`index(cases, fold=True)` 先 `fold_cases`）
- Modify: `src/dataquality_agent/agents/diagnose.py`（`assemble_evidence` 调 `rerank` + `no_type_match` abstention 标记）
- Test: `tests/test_retriever.py`、`tests/test_diagnose.py`（或新增 integration 测试）

**Interfaces:**
- Consumes: `fold_cases`（Task 3）、`rerank`/`causal_factor`（Task 4）、`no_type_match` tier（Task 1）。

- [ ] **Step 1: 写失败测试** — `test_index_fold_collapses`（`Retriever.index` 传两条同签名案例，fold 后 `ret.docs` 只有 1 条且带 `verified_count`）；`test_index_fold_false_keeps_all`（`fold=False` 保留 2 条）；`test_assemble_evidence_abstains_on_no_type_match`（无同 type 案例时 `assemble_evidence` 返回含 `abstained`/`no_matching_anomaly_type` 的标记，而非「similar cases」行）。

- [ ] **Step 2: 运行确认失败**：`pytest tests/test_retriever.py tests/test_diagnose.py -q`，预期 FAIL。

- [ ] **Step 3: 实现**：`retriever.index` 增 `fold: bool = True`，`fold=True` 时先 `fold_cases`；`diagnose.assemble_evidence` 在 `prefilter` 后若 `tier == "no_type_match"` 则 append 审计行 `similar cases: abstained (no matching anomaly_type)` 并跳过 search；否则 `search` 后调 `rerank(hits, q, lineage)` 再截 `[:3]`。

- [ ] **Step 4: 运行确认通过**：`pytest tests/test_retriever.py tests/test_diagnose.py -q`，预期 PASS。

- [ ] **Step 5: Commit**：`git add src/dataquality_agent/rag/retriever.py src/dataquality_agent/agents/diagnose.py tests/test_retriever.py tests/test_diagnose.py && git commit -m "feat(rag): wire fold into index and rerank into assemble_evidence"`

### Task 6: 全量回归 + 评测脚本适配

**Files:**
- Modify: `scripts/eval_diagdbench_honest.py`（显式 `fold=False`，因 DiagDBench 无结构化字段）
- Modify: `scripts/eval_diagdbench.py`（删除或标注废弃——第一版泄漏脚本）
- Test: 全量 `pytest -q`

- [ ] **Step 1: 适配评测脚本**：`eval_diagdbench_honest.py` 的 `ret.index(cases)` 改 `ret.index(cases, fold=False)`；`eval_diagdbench.py` 顶部 docstring 标注「已废弃：root_causes 泄漏，以 eval_diagdbench_honest.py 为准」。

- [ ] **Step 2: 全量回归**：`python3 -m pytest -q`，预期 325+ tests 全绿（Task 1 删字段、Task 2 改名若波及他处，同步修）。

- [ ] **Step 3: Commit**：`git add scripts/ && git commit -m "test(eval): disable fold for DiagDBench; deprecate leaky eval script"`

## 说明

- P2 评测重设计（跨 schema / OOD / 对抗噪声 / 分层指标）是**独立后续计划**，不在本计划内；本计划验收靠单测 + 全量回归。
- 本计划完成后，再开 `2026-11-29-casestore-eval-ablation.md` 计划，用 §5 的分层指标在 `noise.py` + DiagDBench 上跑消融，兑现 spec §7 的验收口径。
