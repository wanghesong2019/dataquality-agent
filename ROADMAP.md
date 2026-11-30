# Roadmap

> The proposition is frozen. This roadmap is how we grow into it.
>
> **Everything is an assertion; every judgment is evidence-backed.**

This is a *planning basis*, not a contract. It is anchored to [the philosophy](https://wanghesong2019.github.io/dataquality-agent/docs/philosophy) and re-cut on every release — the proposition does not change, the milestones do.

## How to read this

- **Three axes** = the three axioms. **Four seams** = the four extension points.
- Every milestone names which axis/seam it advances and *why now*. The ordering is the philosophy, not a feature list.
- Confidence: ✅ shipped · 🚧 in progress · 🎯 planned · 🔮 directional.

## The three axes

| Axis | What it means for the roadmap |
|---|---|
| **Axiom 1 — Uniformity of assertion** | One assertion has a declaration, a verdict, and evidence. L0 rules / L1 statistics / L2 semantics are *three ways to compute the same verdict* — so "declarative" must grow up that ladder, not sideways. |
| **Axiom 2 — Evidence first-class** | No conclusion without a structured `Evidence`. Every milestone must thread evidence end-to-end (detect → attribute → remediate → evaluate) before it is called done. |
| **Axiom 3 — Determinism first** | Rules before statistics, statistics before LLM. Every step lands with a deterministic CI gate (P7) *before* any LLM-dependent surface expands. |

## The four seams — status → next

| Seam | What it is | Now | Next |
|---|---|---|---|
| `WarehouseAdapter` | the evidence interface | DuckDB · Postgres | StarRocks / … |
| `Detector` | the assertion | declarative L0 (YAML) · tiered L0→L1→L2 funnel + table short-circuit | declarative L1 → L2 |
| `RemediationPolicy` | the remediation assertion | Executor + Critic + reversibility grade + sandbox re-check | auto-fix by rollback tier (Iceberg snapshot) |
| `CaseStore` / RAG | reuse of evidence | four-layer anti-noise retrieval (fold / prefilter / mask / rerank) | memory governance (provenance + validity) |

## Milestones

### Shipped

- **v0.1.0** — pluggable kernel: `WarehouseAdapter` + `DuckDBAdapter`, `Detector` protocol + registry, L0/L1/L2, `dqagent` CLI, `RunStore`, deterministic eval + CI gate. *Axiom 1: the four seams first exist.*
- **v0.1.1** — deferred minors cleared (thresholds wired, no-LLM eval, robustness). *Axiom 3: determinism hardened.*
- **v0.2.0** — the philosophy landed: `Evidence` becomes a structured first-class object; attribution is thinned to a single evidence-consuming LLM call. *Axiom 2: evidence stops being prose and becomes data.*
- **v0.2.1** — measured, not asserted: token blowup fixed, eval flakiness fixed; thin agent 1.000 attribution / ~85k tokens beats the supervisor 0.750 / ~228k. *P7: the thin agent is shipped because it was measured to win, not because it is fashionable.*
- **v0.3.0** — `PostgresAdapter` (first real warehouse) + declarative L0 assertion catalog (YAML → `Detector`). *Axiom 1: the declaration half of an assertion is extracted from code into data; Axiom 2: the evidence interface reaches a real warehouse.*
- **v0.4.0** — reversibility-graded remediation + sandbox re-check, the tiered detection funnel, four-layer anti-noise CaseStore retrieval, and the live dashboard. `Remediation.reversibility` (rollback-ability boundary for auto vs manual), `recheck` node (apply approved fix_sql in an isolated sandbox → re-run detection → `resolved`), `run_detection` rescheduled as a three-tier L0→L1→L2 funnel with table-level short-circuit (`table_missing` fatal / `empty_table` + `allow_empty` whitelist / `schema_drift` removed-column blocks L2 / L2 whitelist + `LIMIT 30` sampling), `rag/` four-layer anti-noise retrieval (fingerprint fold with `root_cause` in signature → type/dynamics prefilter + lineage fallback → mask/bucket → causal+utility rerank + raw-cosine OOD gate; the query carries only observable `anomaly_type`, never `root_cause`), 7-beat dashboard, narrative observability bill, ¥ cost. *Axiom 3: the "propose → approve → verify" loop closes and the "rules before statistics before LLM" ladder becomes a real scheduler. Notes: re-check is the **weak form** (guardrail #7 open); column-level short-circuit and L1 grey-zone wake-up are reserved interfaces.*

### Planned (ordered by the philosophy)

- **v0.5.0** 🎯 — declarative **L1** (freshness / volume / distribution / schema / lineage). Requires the historical-baseline-snapshot concept deferred from v0.2. *The "statistics" rung of the L0→L1→L2 ladder.*
- **Verification against a baseline** 🔮 — a *verify* surface beside `detect`/`run`: prove a table is *correct*, not just that it has no anomalies. Auto-discover a trusted baseline table (`score = lineage-affinity ×0.5 + dimension-overlap ×0.3 + metric-overlap ×0.2`; Top-1 ≥0.7 selects, <0.7 unions several, Top-5 <0.3 degrades), generate template verification SQL against it, and grade `PASS`/`WARNING`/`FAIL` on quantitative thresholds. *Axiom 2: "is this data correct" becomes a graded verdict with evidence. Sourced from Alibaba's verify-data practice.* The deterministic detector backlog this pulls in:
  - **JOIN fan-out ratio** (L0) — `rows_after / rows_before`; =1.00 pass, 1.00–1.01 warn, >1.01 fail. The single most common review-rejection cause; no detector checks the ratio generically today.
  - **Date-dimension join integrity** (L0/L1) — format/timezone alignment, T-1 partition present.
  - **Float tolerance** (`|diff| < 1e-6` counts as 0) — the float-vs-DECIMAL boundary we already hit cleaning demo data.
  - **Eight code-diff risk signals** (a checklist for the iteration / caliber-migration scenario) — string-compare `'10'>'1'`, NULL/default assumptions, T-0 vs T-1 window, UNION-ALL arm hit-rate 0%/100%, field-caliber vs field-name, EXPLODE/CUBE additivity, float accumulation. The data-detectable half (JOIN fan-out, NULL assumptions, date-window, hit-rate, float) is a detector today; the rest need reading ETL *code*, a new input surface beside `WarehouseAdapter`.
- **v0.6.0** 🎯 — declarative **L2** semantic assertions + **memory governance** for the case store (provenance + validity period, killing anti-pattern #6 "memory as RAG"). *The "LLM" rung, landing on evidence, plus the reuse-of-evidence seam gets governance.*
  - **Acceptance — escalation gate**: L2 runs *only* when an assertion's deterministic verifier returns `undecidable` (reason: missing column/table, no baseline snapshot, or a natural-language declaration). The input is an evidence package, the output a structured verdict. "No anomaly found" is a *pass*, never a reason to invoke L2.
  - **Prerequisite**: per-assertion observability — turn the silent `except` in `run_catalog_checks` into an `undecidable(reason=...)` signal (today deferred-minor #5), so the runner can see *which* assertions bailed and escalate exactly those.
- **v1.0** 🔮 — thin platform shell (`dqagent serve` → dashboard + HITL) as a first-class deployment. *The seams stop being a library and become a service.*
- **SafeSQL hardening** 🎯 — swap the regex/`startswith("select")` guard for a real SQL parser (`sqlglot`): parse the AST, reject non-`SELECT` / multi-statement at the AST level, extract tables from CTEs / subqueries / schema-qualified names. *Today it's an inline TODO in `remediate.py` ("非真解析器，生产换 sqlglot"). Parsing/validation only — not a dialect-translation layer (guardrail #2 holds).*

## Why this order

- **L0 before L1 before L2** *is* Axiom 3 — "rules before statistics, statistics before LLM". Declarative follows the same ladder: extract the deterministic verdict first, then the statistical, then the semantic.
- **Evidence-first means no layer ships until its anomalies carry `Evidence`** (Axiom 2). We do not bolt attribution onto detection later; each layer is born carrying its own evidence.
- **Each step lands with a deterministic CI gate before the LLM surface expands** (Axiom 3 + P7). Cost-normalized success rate + pass^k, not vibes, decide what ships.

## Guardrails — what the roadmap refuses

These are the [anti-patterns](https://wanghesong2019.github.io/dataquality-agent/docs/philosophy#what-violates-the-philosophy) as a negative roadmap; any milestone that would require one is out of order.

1. No Turing-complete assertion DSL for L0 — YAML expresses "table + column + condition + threshold" only.
2. No SQL dialect translation layer — dialect differences stay inside each detector's reference implementation.
3. No agents-for-the-sake-of-agents — decompose only with evidence that it pays.
4. No blanket metadata preload — the adapter answers on demand (P3).
5. No "fix claimed without re-check" — remediation is verified offline on a cloned warehouse. ✅ *shipped: the `recheck` node applies the fix in an isolated sandbox and re-runs detection.*
6. No memory-as-RAG — a case store must carry provenance and a validity period.
7. No re-check that re-runs the failing logic — remediation is verified offline against an *independently constructed* logical check, not by re-running the detector that flagged it. Re-deriving with the same JOIN/aggregation proves execution-consistency, not correctness. ⚠️ *current `recheck` is the weak form (re-runs `run_detection`, the same detectors); the independent logical check is still open.*

## How this evolves

- **The proposition is frozen**, like Flink's "everything is a stream".
- **Axioms can grow** — e.g. someday "contract" (schema contract) becomes a fourth kind of assertion.
- **Principles iterate** with practice; each change is recorded in the changelog with its *why*.
- **Anti-patterns accrete per release** — every newly discovered way to violate the philosophy is appended here.
