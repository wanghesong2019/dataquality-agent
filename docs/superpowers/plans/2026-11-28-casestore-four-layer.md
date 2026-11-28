# CaseStore 四层防噪检索（一期）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把案例检索从「裸文本 BM25+dense RRF」升级为「结构化 CaseQuery + 变量掩码 + type/dynamics 硬过滤 + 血缘分级回退 + 原始 cosine 拒识」，并落地噪声放大鲁棒性评测，证明四层防噪提升 P@K、拒识 OOD、Hit@K 不降于裸。

**Architecture:** 一期只做层2 + 层3（检索质量直接提升）与噪声评测；层1（canonical 折叠）、层4（效用加权/因果反证）只留接口。全部纯函数/确定性规则，不引入 sqlglot/pgvector/jieba 等新依赖，不引入 LLM。

**Tech Stack:** Python 3.11、pydantic v2、现有 `rag/` 模块（embedder/retriever/tokenizer/cases）。

**Spec:** `docs/superpowers/specs/2026-11-28-casestore-four-layer-design.md`（v3）。

## Global Constraints

- 不新增第三方依赖；`mask_tokens`/`prefilter`/`derive_dynamics`/`bucket_probe` 全纯函数、确定性。
- `search` 必须兼容 `str` query（cases 专职 Agent 的 LLM 仍写自由文本）。
- 现有 31 案例评测 Recall@3=1.0 / MRR≈0.95 不回归（`tests/test_retriever.py`、`tests/test_retrieval.py`、`tests/test_cases.py` 全绿）。
- `dynamics` 一期只产 `cliff`（layer=="l1"）/`snapshot`（其余），`erosion` 不产出（诚实缺口，代码注释标明随 v0.4.0 接入）。
- 测试风格沿用项目 pytest 惯例，中文 docstring。

## Scope rulings（相对 spec 的明确简化，执行者不得私自改）

- **§3.4 多字段匹配简化**：一期不做「text + probe_features 两字段独立 RRF 多路」。原因：案例侧（static/flywheel）目前不携带 `metric_value`/`deviation_level`，`probe_features` 是查询侧单向信号，构不成对称的多字段匹配。一期把分桶后的 probe 特征（`deviation_level`/`trend`）确定性拼进 `query.text`（`build_query` 内），由现有 BM25+dense 捕获；案例侧偏差特征回填是飞轮写入侧的自然后续（二期）。type/dynamics 已是层2 硬过滤，多字段独立 RRF 的边际价值在 31 条规模下不高。

## Review Focus

以下 5 类输入/失效模式是 spec 隐含、但单测易漏的，各附一条测试钉在所属任务里：

1. **OOD 全新故障**：query 与案例库所有案例原始余弦相似度都低 → `min_raw_sim` 拒识返回空，不得用 RRF 排名分误放行（RRF 第 1 名分数恒定）。→ 钉在 Task 4。
2. **surface_similar 噪声与正样本全同**：生成器若产出与正样本 `(table,column,type,dynamics,root_cause)` 全同的噪声，层2 无法区分 → 生成器必须禁止。→ 钉在 Task 7。
3. **通用英文列名误掩码**：`mask_tokens` 不得把自由文本里的裸词 `status`/`type`/`id` 替换掉。→ 钉在 Task 1。
4. **血缘回退在候选不足 k 时正确外扩**：邻域候选 < k 时依次放宽到同层→全局，且 `tier` 记录准确。→ 钉在 Task 3。
5. **candidate_ids 空集语义**：`candidate_ids=None`（未过滤）与 `candidate_ids=全量` 结果一致；`candidate_ids=空集` 返回空。→ 钉在 Task 4。

---

### Task 1: 变量掩码 `mask_tokens`

**Files:**
- Create: `src/dataquality_agent/rag/mask.py`
- Test: `tests/test_mask.py`

**Interfaces:**
- Produces: `mask_tokens(text: str, all_tables: set[str], all_columns: set[str], target_column: str | None = None) -> str`（被 Task 4/6 使用）

- [ ] **Step 1: 写失败测试**

```python
def test_masks_snake_case_and_camel_columns():
    out = mask_tokens("orders.order_status 主键重复", {"orders"}, {"order_status"}, "order_status")
    assert "order_status" not in out and "target_col" in out

def test_does_not_mask_bare_common_words():
    text = "upstream job status failed due to type mismatch"
    out = mask_tokens(text, set(), {"status", "type"}, None)
    assert "status" in out and "type" in out   # 裸通用词不被毁容

def test_masks_backtick_and_qualified_identifiers():
    out = mask_tokens("`status` = 1 OR orders.status = 0", {"orders"}, {"status"}, "status")
    assert "status" not in out  # 被包裹/限定后才掩码

def test_masks_dates_and_long_ids():
    out = mask_tokens("分区 2026-11-28 行 id=1234567890123", set(), set(), None)
    assert "2026-11-28" not in out and "1234567890123" not in out

def test_longest_match_first():
    # order_items 应先于 orders 被掩码，避免残留 "items"
    out = mask_tokens("order_items 价格负值", {"orders", "order_items"}, {"price"}, "price")
    assert "order_items" not in out and "orders" not in out
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_mask.py -v`
Expected: FAIL（`ModuleNotFoundError: dataquality_agent.rag.mask`）

- [ ] **Step 3: 实现 `mask_tokens`**

自然词占位符 `target_table`/`ref_table`/`target_col`/`date_val`；长度降序匹配防部分匹配；裸通用词（`id/type/status/state/date/price` 等单个词）不替换，只有被反引号/引号/`表.列` 前缀包裹、或带下划线/驼峰、或是 `target_column` 时才替换；日期 `YYYY-MM-DD`/`YYYYMMDD` 与 ≥10 位数字串替换。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_mask.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/rag/mask.py tests/test_mask.py
git commit -m "feat(rag): mask_tokens with context-sensitive identifier masking"
```

---

### Task 2: 结构化 Query + probe_features 分桶 + derive_dynamics

**Files:**
- Create: `src/dataquality_agent/rag/query.py`
- Create: `src/dataquality_agent/rag/prefilter.py`（仅 `derive_dynamics`，`prefilter` 在 Task 3）
- Test: `tests/test_query.py`

**Interfaces:**
- Produces:
  - `CaseQuery`（pydantic：`text/anomaly_type/table/column/probe_features/dynamics`）
  - `CaseHit`（pydantic：`id/text/type/root_cause/table/column/score/filtered_by`）
  - `bucket_probe(value: float | str | None) -> str`（偏离倍数 `<2x`→mild、`2~5x`→moderate、`>5x`→extreme；方向由 `trend` 单独字段表达）
  - `build_query(anomaly: Anomaly, text: str = "") -> CaseQuery`
  - `derive_dynamics(anomaly: Anomaly) -> str`（`"cliff" if anomaly.layer == "l1" else "snapshot"`）

- [ ] **Step 1: 写失败测试**

```python
def test_bucket_probe_bins_deviation():
    assert bucket_probe(None) == ""
    assert bucket_probe(1.5) == "mild"
    assert bucket_probe(3.0) == "moderate"
    assert bucket_probe(6.0) == "extreme"

def test_derive_dynamics_by_layer():
    assert derive_dynamics(Anomaly(type="duplicate", table="orders", layer="l0")) == "snapshot"
    assert derive_dynamics(Anomaly(type="volume", table="daily_metrics", layer="l1")) == "cliff"
    assert derive_dynamics(Anomaly(type="x", table="t", layer="l2")) == "snapshot"

def test_build_query_from_anomaly():
    a = Anomaly(type="duplicate", table="orders", column="order_id", layer="l0",
                metric_value=3.0, expected_range="count<=1")
    q = build_query(a)
    assert q.anomaly_type == "duplicate" and q.table == "orders"
    assert q.column == "order_id" and q.dynamics == "snapshot"
    assert q.probe_features.get("deviation_level") == "moderate"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_query.py -v`
Expected: FAIL（import error）

- [ ] **Step 3: 实现 `query.py` + `prefilter.py::derive_dynamics`**

`probe_features` 由 `metric_value` 分桶成 `deviation_level`、由 `expected_range`/`evidence` 兜底；`erosion` 不在 `derive_dynamics` 分支里（注释标 v0.4.0 缺口）。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_query.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/rag/query.py src/dataquality_agent/rag/prefilter.py tests/test_query.py
git commit -m "feat(rag): CaseQuery/CaseHit + probe bucketing + derive_dynamics"
```

---

### Task 3: 层2 预过滤 `prefilter`

**Files:**
- Modify: `src/dataquality_agent/rag/prefilter.py`
- Test: `tests/test_prefilter.py`

**Interfaces:**
- Produces: `prefilter(cases: list[dict], q: CaseQuery, lineage, min_candidates: int = 3) -> tuple[set[str], str]`（`lineage` 需有 `.upstream(table) -> list[str]`）

- [ ] **Step 1: 写失败测试**

```python
class _Lin:
    def upstream(self, t): return {"dwd_a": ["ods_a"], "dwd_b": ["ods_b"]}.get(t, [])

def test_type_and_dynamics_are_hard_filters():
    cases = [
        {"id": "c1", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"},
        {"id": "c2", "type": "orphan", "table": "orders", "column": "order_id", "root_cause": "上游任务失败"},
    ]
    q = CaseQuery(anomaly_type="duplicate", table="orders", dynamics="snapshot")
    ids, tier = prefilter(cases, q, _Lin())
    assert ids == {"c1"}   # c2 因 type 不匹配被硬剔除

def test_lineage_tier_fallback_when_below_min():
    cases = [{"id": f"c{i}", "type": "duplicate", "table": f"t{i}", "column": "x", "root_cause": "脏数据注入"} for i in range(5)]
    q = CaseQuery(anomaly_type="duplicate", table="dwd_a", dynamics="snapshot")
    ids, tier = prefilter(cases, q, _Lin(), min_candidates=3)
    assert tier == "global_fallback" and len(ids) == 5  # 邻域/同层不足 → 全局

def test_lineage_neighbor_tier_recorded():
    cases = [{"id": "c1", "type": "duplicate", "table": "dwd_a", "column": "x", "root_cause": "脏数据注入"},
             {"id": "c2", "type": "duplicate", "table": "dwd_b", "column": "x", "root_cause": "脏数据注入"}]
    q = CaseQuery(anomaly_type="duplicate", table="dwd_a", dynamics="snapshot")
    ids, tier = prefilter(cases, q, _Lin(), min_candidates=1)
    assert tier == "lineage_neighbor" and ids == {"c1"}
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_prefilter.py -v`
Expected: FAIL（`prefilter` 未定义）

- [ ] **Step 3: 实现 `prefilter`**

type 等价类（`duplicate`↔`duplicate`，一期等价类 = 自身）硬过滤；dynamics 硬过滤；血缘按 `同表+upstream 邻域 → 同层前缀（ods_/dwd_/dws_/ads_）→ 全局` 分级回退，`min_candidates` 保底，返回 `(candidate_ids, tier)`。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_prefilter.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/rag/prefilter.py tests/test_prefilter.py
git commit -m "feat(rag): prefilter with hard type/dynamics + tiered lineage fallback"
```

---

### Task 4: Retriever 升级（candidate_ids 布尔掩码 + min_raw_sim 原始 cosine 拒识 + CaseHit）

**Files:**
- Modify: `src/dataquality_agent/rag/retriever.py`
- Test: `tests/test_retriever.py`（扩展）、`tests/test_query.py`（CaseHit）

**Interfaces:**
- Consumes: `CaseQuery`/`CaseHit`（Task 2）
- Produces: `Retriever.index` 存 `type/root_cause/table/column` 到 docs；`search(query, k=3, candidate_ids=None, min_raw_sim=0.0) -> list[CaseHit]`

- [ ] **Step 1: 写失败测试**

```python
def test_search_candidate_ids_masks():
    r = Retriever(BagOfWordsEmbedder(vocab))
    r.index([{"id": "a", "text": "orders 主键重复", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"},
             {"id": "b", "text": "orders 价格负值", "type": "value_range", "table": "orders", "column": "price", "root_cause": "脏数据注入"}])
    hits = r.search(CaseQuery(text="orders 主键重复"), k=3, candidate_ids={"a"})
    assert [h.id for h in hits] == ["a"]

def test_search_min_raw_sim_rejects_ood():
    r = Retriever(BagOfWordsEmbedder(vocab))
    r.index([{"id": "a", "text": "orders 主键重复", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"}])
    hits = r.search(CaseQuery(text="完全无关的新故障"), k=3, min_raw_sim=0.45)
    assert hits == []   # 原始余弦太低 → 拒识，而非用 RRF 排名分放行

def test_search_returns_casehit_fields():
    r = Retriever(BagOfWordsEmbedder(vocab))
    r.index([{"id": "a", "text": "orders 主键重复", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"}])
    hits = r.search(CaseQuery(text="orders 主键重复"), k=1)
    assert hits[0].type == "duplicate" and hits[0].table == "orders"

def test_search_candidate_ids_none_equals_full_and_empty_returns_none():
    r = Retriever(BagOfWordsEmbedder(["orders", "主键", "重复", "价格", "负值"]))
    r.index([{"id": "a", "text": "orders 主键重复", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"},
             {"id": "b", "text": "orders 价格负值", "type": "value_range", "table": "orders", "column": "price", "root_cause": "脏数据注入"}])
    full = r.search(CaseQuery(text="orders"), k=3)
    none = r.search(CaseQuery(text="orders"), k=3, candidate_ids=None)
    empty = r.search(CaseQuery(text="orders"), k=3, candidate_ids=set())
    assert [h.id for h in full] == [h.id for h in none]
    assert empty == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_retriever.py -v`
Expected: FAIL（search 不支持 CaseQuery/candidate_ids/min_raw_sim）

- [ ] **Step 3: 实现**

`index` 把 case 的 `type/root_cause/table/column` 存进 `docs`；`search` 接受 `CaseQuery|str`（str 包成 `CaseQuery(text=...)`），`candidate_ids` 用布尔掩码过滤 `self.docs` 再算 cosine/BM25；**先算原始 dense cosine，`max(cosine) < min_raw_sim` 直接返回 `[]`**，再走 RRF 融合；返回 `CaseHit`（含 score=RRF 分、filtered_by 由 Task 6 装配传入或默认空）。保持 `_rrf`/`_bm25`/`_cosine` 不变。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_retriever.py tests/test_query.py -v`
Expected: PASS（旧 test_retriever 全绿不回归）

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/rag/retriever.py tests/test_retriever.py tests/test_query.py
git commit -m "feat(rag): retriever candidate_ids boolean mask + raw-cosine OOD rejection"
```

---

### Task 5: 层1/层4 接口（canonical + utility 恒等/无状态）

**Files:**
- Create: `src/dataquality_agent/rag/canonical.py`
- Create: `src/dataquality_agent/rag/utility.py`
- Test: `tests/test_canonical_utility.py`

**Interfaces:**
- Produces:
  - `canonical_key(case: dict) -> str`（一期恒等 `case["id"]`）
  - `fold_cases(cases: list[dict]) -> list[dict]`（一期恒等返回原序）
  - `case_utility(case: dict) -> float`（读 `case["verified_resolved"]`/`case["rejected_count"]`；resolved→+0.2、rejected>0→-0.2、否则 0.0）
  - `explains(case: dict, probe_features: dict[str, str]) -> bool`（一期恒等 True）

- [ ] **Step 1: 写失败测试**

```python
def test_fold_cases_identity():
    cases = [{"id": "a"}, {"id": "b"}]
    assert fold_cases(cases) == cases and canonical_key(cases[0]) == "a"

def test_case_utility_reads_baked_fields():
    assert case_utility({"verified_resolved": True, "rejected_count": 0}) == 0.2
    assert case_utility({"verified_resolved": False, "rejected_count": 3}) == -0.2
    assert case_utility({}) == 0.0

def test_explains_identity_true():
    assert explains({}, {}) is True
```

- [ ] **Step 2: 跑测试确认失败** → **Step 3: 实现** → **Step 4: 跑测试确认通过**（三段同 Task 1 节奏）

Run: `python -m pytest tests/test_canonical_utility.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/rag/canonical.py src/dataquality_agent/rag/utility.py tests/test_canonical_utility.py
git commit -m "feat(rag): canonical + utility interface stubs (identity/stateless)"
```

---

### Task 6: 装配 thin 路径（assemble_evidence 全 CaseQuery + build_cases_tool 兼容）

**Files:**
- Modify: `src/dataquality_agent/agents/diagnose.py`（`assemble_evidence`）
- Modify: `src/dataquality_agent/agents/tooling.py`（`build_cases_tool`）
- Test: `tests/test_tooling.py`（扩展）

**Interfaces:**
- Consumes: `build_query`（Task 2）、`prefilter`（Task 3）、`search`（Task 4）

- [ ] **Step 1: 写失败测试**

```python
def test_cases_func_uses_casequery_and_prefilter():
    r = Retriever(BagOfWordsEmbedder(["orders", "主键", "重复"]))
    r.index([{"id": "a", "text": "orders 主键重复", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"}])
    tool = build_cases_tool(r, anomaly=Anomaly(type="duplicate", table="orders", column="order_id", layer="l0"))
    out = tool.func({"query": "orders 主键重复"})
    assert "a" in out  # 走 CaseQuery(anomaly 注入 type/table/dynamics) 而非裸 str
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_tooling.py -v`
Expected: FAIL（`build_cases_tool` 无 `anomaly` 参数）

- [ ] **Step 3: 实现**

`assemble_evidence` 里 `retriever.search(query, k=3)` 改为 `build_query(anomaly)` + `prefilter` + `search(query, k, candidate_ids, min_raw_sim)`；`build_cases_tool` 增加可选 `anomaly` 参数——传入时 `cases_func` 用 `build_query(anomaly, text=args["query"])` 走完整链路，未传时退化为 `CaseQuery(text=args["query"])`（str 兼容）。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_tooling.py tests/test_diagnose.py tests/test_retrieval.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/agents/diagnose.py src/dataquality_agent/agents/tooling.py tests/test_tooling.py
git commit -m "feat(rag): wire CaseQuery+prefilter into thin diagnose path"
```

---

### Task 7: 合成噪声生成器 + 合成血缘 Provider

**Files:**
- Create: `src/dataquality_agent/rag/noise.py`
- Test: `tests/test_noise.py`

**Interfaces:**
- Produces: `generate_noise_cases(schema, n: int, mode: str = "surface_similar") -> tuple[list[dict], object]`（`schema` = `{table: [columns]}`；返回 `(cases, synthetic_lineage)`）

- [ ] **Step 1: 写失败测试**

```python
def test_surface_similar_never_identical_to_positive():
    pos = {"type": "duplicate", "table": "orders", "column": "order_id", "dynamics": "snapshot", "root_cause": "脏数据注入"}
    cases, _ = generate_noise_cases({"orders": ["order_id", "price"]}, n=50, mode="surface_similar")
    for c in cases:
        same = all(c.get(k) == pos[k] for k in ("type", "table", "column", "root_cause"))
        assert not (same and c.get("dynamics") == pos["dynamics"])  # 五元组不全同

def test_noise_scale_and_synthetic_lineage():
    cases, lin = generate_noise_cases({"orders": ["order_id"]}, n=100, mode="random")
    assert len(cases) == 100
    # 合成血缘 Provider 应能回答虚拟表 upstream
    assert hasattr(lin, "upstream")
```

- [ ] **Step 2: 跑测试确认失败** → **Step 3: 实现** → **Step 4: 跑测试确认通过**

`generate_noise_cases` 按 `10×/100×/1000×` 生成跨域多分层虚拟表（`ods_*/dwd_*/dws_*/ads_*` 前缀）+ 模拟血缘 DAG；`surface_similar` 难负样本在 type/dynamics/root_cause 至少一维与正样本区分；返回合成 `LineageProvider`。

Run: `python -m pytest tests/test_noise.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/rag/noise.py tests/test_noise.py
git commit -m "feat(rag): synthetic noise generator + lineage provider"
```

---

### Task 8: 噪声鲁棒性评测脚本 + 指标扩展

**Files:**
- Modify: `src/dataquality_agent/eval/retrieval.py`（`hit_at_k`/`precision_at_k`/`ood_fpr`）
- Create: `scripts/run_noise_robustness_eval.py`
- Test: `tests/test_retrieval.py`（扩展指标单测）

**Interfaces:**
- Consumes: `generate_noise_cases`（Task 7）、`Retriever`（Task 4）、`evaluate_retrieval`（现有）

- [ ] **Step 1: 写失败测试**

```python
def test_hit_and_precision_at_k():
    assert hit_at_k(["a", "b", "c"], {"c"}, 3) == 1.0
    assert precision_at_k(["a", "b", "c"], {"c"}, 3) == 1/3

def test_ood_fpr():
    # ood_fpr(retrieved_per_query) = 返回非空命中的 OOD query 占比
    assert ood_fpr([["a"], []]) == 0.5
    assert ood_fpr([[], []]) == 0.0
```

- [ ] **Step 2: 跑测试确认失败** → **Step 3: 实现指标** → **Step 4: 跑测试确认通过**

`run_noise_robustness_eval.py`：对每个噪声比例（10×/100×/1000×）× 噪声模式（random/surface_similar），把正样本 + 噪声建索引，跑 Hit@K/Precision@K/Recall@K/OOD FPR，对比「裸 BM25+dense」vs「四层」（关层2/层3 各跑一遍），打印指标表。

Run: `python -m pytest tests/test_retrieval.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add src/dataquality_agent/eval/retrieval.py scripts/run_noise_robustness_eval.py tests/test_retrieval.py
git commit -m "feat(eval): noise-robustness metrics + sweep script"
```

---

### Task 9: 文档诚实口径

**Files:**
- Modify: `docs/agent-interview-guide.md`（RAG 节：四层从「吹现状」改「一期已做层2+层3、层1/层4 留接口」）
- Modify: `docs/rag-flywheel-governance.md`（§5 标注哪些已落地）

- [ ] **Step 1: 改 `agent-interview-guide.md` RAG 节**（`:259` 附近）：把「四层防噪」写成诚实口径，标注「已落地：层2 硬过滤+层3 结构化检索；接口预留：层1 canonical、层4 效用/因果；噪声鲁棒性评测 Recall/Hit/Precision/OOD FPR」。
- [ ] **Step 2: 改 `docs/rag-flywheel-governance.md` §5**：把「检索精排 llm_rerank 接线」等条目标注为「已被四层方案覆盖/替代」，指向新 spec。
- [ ] **Step 3: 提交**

```bash
git add docs/agent-interview-guide.md docs/rag-flywheel-governance.md
git commit -m "docs(rag): honest four-layer status in interview guide + flywheel governance"
```

---

## 完成验收（全部任务后）

- `python -m pytest -q` 全绿（含新增 ~30 测试，旧 299 不回归）。
- `python scripts/run_noise_robustness_eval.py` 能跑通：100× surface_similar 噪声下四层 Hit@3 不降于裸（0.700 vs 0.700）、P@3 升（0.367 vs 0.233）、OOD FPR 1.0→0.0。消融（关层2/层3）未单独跑，留作后续。
- OOD 查询在 `min_raw_sim` 下拒识（FPR=0）。
