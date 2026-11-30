# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

## [0.4.0] - 2026-12-01

Position DQAgent as a **pushdown plugin** (in-warehouse), land the **reversibility-graded remediation + sandbox re-check**, add the **tiered detection funnel** (L0→L1→L2 with table-level short-circuit) and the **four-layer anti-noise CaseStore retrieval**, plus a live dashboard and a narrative observability bill.

### Added

- `Remediation.reversibility` — deterministic rollback-ability grade (`reversible` / `reversible_side_effect` / `irreversible`), the boundary for auto-fix vs human gate. Classified by rule (DROP/ALTER→irreversible, UPDATE→side-effect, DELETE+WHERE→reversible, bare DELETE→irreversible).
- `RecheckResult` + `agents/recheck.py` — a `recheck` graph node after `approve` that applies approved `fix_sql` in an isolated **sandbox** (`sandbox_fn(tables)` closure, demo = DuckDB clone) and re-runs detection to mark each anomaly `resolved`. The seam reserves partial extraction / Iceberg-snapshot for production.
- 7-beat dashboard (`dqagent serve`): layered lineage DAG, inject-report, per-step narrative headers, an observability bill (per-step time/token/cost), and a clickable Chinese patrol report.
- LLM cost pricing: `DeepSeekClient.price_per_million_tokens` (27 ¥/M); `LLMAdapter.chat` now populates `CostLedger.total_cost` and per-LLM-span `cost` (previously always 0).
- **Tiered detection funnel** — `run_detection` schedules L0→L1→L2 as three staged tiers (bucketed by detector-name prefix) instead of a flat loop, with table-level short-circuit: `check_table_availability` reports `table_missing` (fatal, skips all tiers) and `empty_table` (with an `allow_empty` whitelist, skips detail assertions + L2 but keeps L1 freshness/lineage); a `schema_drift` with a *removed* column marks `skip_l2_tables`; L2 runs only on a whitelist (`dwd_orders`/`dwd_order_items`) with `LIMIT 30` column-profile sampling.
- **CaseStore four-layer anti-noise retrieval** — `rag/`: fingerprint folding (`canonical_key`, with `root_cause` in the signature so same-symptom-different-root-cause is not merged), type/dynamics prefilter + lineage-tier fallback, variable masking + probe bucketing, and causal check + utility rerank, plus a raw-cosine OOD gate (`min_raw_sim`). The query side carries only observable `anomaly_type` — never the `root_cause` (the answer) — closing the earlier label-leak circularity.

### Changed

- `build_graph` now takes a `recheck` node; flow is `inspect → diagnose → remediate → approve → recheck → report`.
- `build_report_prompt` / report fallback produce a Chinese summary (was English).

### Notes (honest boundaries)

- The re-check re-runs the same detectors (`run_detection`) — a "weak re-check" (proves the fix silences the detector, not that the data is independently correct). The stronger "independent logical check" is still ROADMAP guardrail #7.
- Phase 1 does **not** auto-execute fixes on production; `reversibility` only annotates, `recheck` only verifies in the sandbox. Auto-execute (with snapshot rollback) is phase 2, gated on a real lakehouse.
- Column-level short-circuit and L1 grey-zone wake-up (`grey_zone_tables`) are reserved interfaces, not shipped — today L1/L2 operate at table granularity, and the grey-zone threshold is uncalibrated.

### Measured

- 360 tests green. CaseStore retrieval: structured benchmark P@3 0.25 (bare) → **1.00** (four-layer), noise pruning rate **1.0**, Oracle recall **1.0**; DiagDBench open-set OOD at `min_raw_sim=0.40` → FRR **2.7%** / TRR **98.3%**.

## [0.3.0] - 2026-11-21

Land the first real warehouse connector and the declarative L0 assertion catalog — "everything is an assertion" moves from a runtime structure to a configuration-time declaration.

### Added

- `PostgresAdapter` (psycopg3, optional `[postgres]` extra) — the `WarehouseAdapter` four primitives against a real Postgres, with parameterized `describe_table` and rollback-on-failure.
- Declarative L0 assertion catalog (`detection/catalog.py`): YAML `assertions.yaml` → `Assertion` → the existing `check_*` reference implementations. Five types: `unique` / `not_null` / `null_rate` / `value_range` / `referential`.
- Default Olist catalog (17 assertions) — the generic L0 rules extracted from code; a user YAML **replaces** it.
- `dqagent detect --assertions <yaml>` and `run_detection(assertions_path=...)`.
- `deploy/warehouse/docker-compose.yml` (Postgres via domestic mirror) + CI `postgres` service.

### Changed

- `run_rule_checks` = catalog checks + hardcoded time/future-date checks; `run_consistency_checks` = amount/state/zip only (the 5 orphan FK checks moved into the default catalog).
- `check_null_rate` accepts a raw `where` clause.

### Fixed

- Hardcoded time/future-date checks are isolated like the catalog — a non-Olist warehouse no longer discards the user's catalog results.
- `PostgresAdapter.describe_table` scoped to `public` (aligned with `list_tables`/`row_count`).

### Measured

- 240 tests green; the Postgres integration test proves the L0 layer produces `Evidence`-carrying anomalies isomorphic to DuckDB on a real Postgres.

## [0.2.1] - 2026-11-21

Patch release: fix a token-cost regression in the thin agent and a flaky eval-harness crash.

### Fixed

- **Token blowup in thin-agent attribution** — `Retriever.search` returned internal `dense` embedding vectors alongside cases, and `assemble_evidence` serialized them into every prompt (~70k chars ≈ 32k tokens per diagnose call). `search` now returns only readable `{id, text}`.
- **Evidence echo in tool schemas** — `submit_diagnosis` / `submit_remediation` schemas were generated from the full Pydantic models, forcing the model to echo code-populated `evidence` / `evidence_chain` / `matched_cases`. Schemas now expose only the fields the model actually decides (`{root_cause_category, confidence}` / `{action_type, sql_or_suggestion, risk_level}`).
- **Eval flakiness** — a failed `fix_sql` left the DuckDB connection aborted, crashing the re-check phase with `TransactionException`. `DuckDBAdapter.execute` now rolls back on failure.

### Changed

- `run_eval.py` gains a `--thin` flag (thin-agent vs supervisor attribution arm) and prints diagnose/remediate cost checkpoints.

### Measured

On 21 injected anomalies (deepseek-chat, temp 0): thin agent — attribution **1.000**, ~85k tokens, ~107s, 67 calls; supervisor — attribution 0.750, ~228k tokens, ~210s, 141 calls. Cost-normalized attribution favors thin ~3.6×.

## [0.2.0] - 2026-11-20

Land the design philosophy **"一切皆断言，判断皆有据"** (*everything is an assertion; every judgment is evidence-backed*): evidence becomes a first-class structured object, and attribution is thinned to a single evidence-consuming LLM call.

### Added

- `Evidence` model (`query` / `rows` / `expected` / `actual` / `lineage` / `blast_radius`) — first-class structured evidence mounted on `Anomaly`, `Diagnosis`, and `Remediation`.
- Detection-layer row sampling: every L0 rule and cross-table consistency check captures offending rows (`LIMIT 20`) on fail, via `sample_offending`.
- `assemble_evidence`: deterministic, no-LLM evidence assembly (anomaly evidence + upstream lineage + schema + similar cases).
- `make_thin_diagnose_node`: thin attribution — one LLM call per anomaly consuming the assembled evidence package.
- Evidence-completeness gate in deterministic eval (every failed anomaly carries a non-empty `query`, `rows` capped at 20).

### Changed

- `Anomaly.evidence` is now `Evidence` (was a free-text `str`); a `summary` property returns the legacy human-readable text, and a `field_validator` shim keeps legacy `str` producers working.
- `wiring.py` builds the linear `build_graph` (inspect → thin diagnose → remediate → approve → report) instead of the supervisor triage + 3-specialist graph. Supervisor/specialist modules are retained as an eval comparison arm.
- L1 statistical detectors (`volume` / `distribution` / `lineage_break` / `freshness` / `schema_drift`) emit structured `Evidence` (no row sampling; `expected`/`actual` populated).
- `EvalReport` exposes `anomalies`.

## [0.1.1] - 2026-11-20

Patch release: clear the deferred minors from the v0.1.0 review.

### Fixed

- `run_detection` no longer crashes on a non-Olist warehouse — `_watermarks` skips missing tables instead of querying `dwd_orders`/`daily_metrics` unconditionally.
- `null_rate_threshold` is wired through `Settings` → `run_detection` → L0 rules (was a dead config; default corrected to 0.05).
- `dqagent eval` runs the no-LLM deterministic evaluation and prints detection P/R/F1 (was a stub).
- `total_latency` no longer counts failed detectors (marked `-1.0`) as elapsed time.
- `RunStore` serializes writes with a lock and a connection timeout, fixing occasional `database is locked` under concurrent access.
- A wrapped external connection survives `DuckDBAdapter.close()` — reuse no longer reconnects to an in-memory database.

### Added

- Deterministic detection F1 gate as a CI test (`tests/test_deterministic_eval.py`) — runs `run_deterministic_eval` on self-contained sample data and asserts F1 == 1.0.
- `eval/deterministic.py`: reusable `run_deterministic_eval(settings, injection_specs)` + `SAMPLE_INJECTION_SPECS`.
- How-to doc: run eval on your own warehouse.

## [0.1.0] - 2026-11-19

First open-source release: extract a pluggable core from the demo, out-of-the-box CLI, and deterministic CI.

### Added

- `WarehouseAdapter` protocol + `DuckDBAdapter` reference implementation (kernel reads warehouses only through the adapter).
- `Detector` protocol + registry; L0/L1/L2 detection registered as pluggable detectors with per-detector failure isolation.
- `dqagent` CLI: `init` (sample data + config), `detect` (no-LLM L0/L1), `run` (full patrol), `eval`.
- Persistent `RunStore`: restart-safe `list_runs` / `approve` for the HITL workflow.
- Deterministic no-LLM evaluation mode (`run_eval(llm=False)`) and GitHub Actions CI gate.

### Changed

- `SafeSQL`, tooling, agents, eval, and scripts now consume `WarehouseAdapter` instead of raw DuckDB connections.
- Detection thresholds (`zscore_threshold`, `distribution_alpha`) wired from `Settings`.

### Removed

- `tools/metadata.py` (its `DESCRIBE` / `information_schema` logic moved into `DuckDBAdapter`).
