<div align="center"><a href="README.md"><img alt="English" src="https://img.shields.io/badge/English-blue" /></a> <a href="README_CN.md"><img alt="简体中文" src="https://img.shields.io/badge/简体中文-red" /></a></div>

<div align="center">
  <img src="assets/logo.png" alt="DQAgent" width="110" />

  <h1>DQAgent</h1>

  <p><em>Data Quality Agent — everything is an assertion; every judgment is evidence-backed</em></p>

  <p>
    <a href="https://wanghesong2019.github.io/dataquality-agent/"><img alt="Docs" src="https://img.shields.io/badge/docs-online-orange" /></a>
    <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-blue" />
    <img alt="Apache 2.0" src="https://img.shields.io/badge/License-Apache_2.0-blue" />
    <a href="https://github.com/wanghesong2019/dataquality-agent/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/wanghesong2019/dataquality-agent/actions/workflows/ci.yml/badge.svg" /></a>
  </p>
</div>

---

An open-source, out-of-the-box **data quality agent** that upgrades traditional rule-and-manual data governance into an **LLM-agent pipeline**: assert → diagnose → remediate → human approval → re-check → report.

> **Documentation**: [wanghesong2019.github.io/dataquality-agent](https://wanghesong2019.github.io/dataquality-agent/) · **Roadmap**: [ROADMAP.md](ROADMAP.md)

> **Positioning**: a **pushdown plugin** that reads every warehouse through one read-only `WarehouseAdapter` interface (SQL pushed to the source engine, not copied out). At runtime it **proposes, then verifies in a sandbox** — remediation plans are graded by **rollback-ability** (`reversible` / `reversible_side_effect` / `irreversible`), high-risk and irreversible fixes go through human approval, and plan effectiveness is re-checked **offline** (apply the plan on an isolated clone and re-run detection). It never mutates your production warehouse directly.

## Demo

<p align="center">
  <img src="assets/demo.gif" alt="DQAgent terminal demo" width="860" />
</p>

On a curated Olist subset (~5k orders) with four injected faults, `dqagent detect` surfaces the anomalies in seconds; `dqagent run` then attributes each root cause, proposes fixes, and routes high-risk changes through human approval.

## Why

Traditional data-quality tools (Great Expectations, Soda, Deequ, Griffin) **detect** but don't **attribute root cause or close the remediation loop**. Metadata catalogs (OpenMetadata, DataHub) have lineage and quality checks but no agentic attribution. This project fills that gap: **agentic data quality** — a pluggable framework where every judgment carries its evidence, turning "a check failed" into "here's why, here's the fix, and here's the approval gate".

## Architecture

```
┌  Thin platform shell (optional)  dqagent serve → FastAPI + dashboard + HITL
├────────────────────────────────────────────────────────────
├  Core library  dataquality_agent  (pip install / import)
│    Detectors (L0 rules → L1 statistical → L2 semantic; tiered funnel & short-circuit)   ← pluggable
│    Thin attribution (deterministic evidence assembly + one LLM call)
│    Remediation (Executor + Critic) · HITL approval · Re-check (sandbox) · Report
│        │  all reads go through one interface
│        ▼
│    WarehouseAdapter  (connect · read-only query · metadata)
│        ├─ DuckDBAdapter (reference) · PostgresAdapter (psycopg3)
│        └─ (roadmap) StarRocks / …
└  Observability  step-level trace + cost ledger
```

**Four pluggable seams**: `WarehouseAdapter` (connect a warehouse) · `Detector` (add a check) · `RemediationPolicy` (teach it how to fix) · `CaseStore/RAG` (domain knowledge).

## Warehouse support

The kernel reads every warehouse through the one `WarehouseAdapter` interface (four read-only primitives: `execute` / `list_tables` / `describe_table` / `row_count`). Adding an engine is a self-contained, high-impact contribution.

| Engine | Adapter | Status |
|---|---|---|
| DuckDB | `DuckDBAdapter` (in-core reference) | ✅ Supported |
| PostgreSQL | `PostgresAdapter` (psycopg3, `[postgres]` extra) | ✅ Supported (v0.3.0) |
| StarRocks | — | 🚧 Roadmap |
| ClickHouse · Doris · MySQL · Snowflake · BigQuery · Hive · Spark · Flink | — | 🙋 Help wanted — see [adding an adapter](CONTRIBUTING.md#6-adding-a-warehouse-adapter) |

## Quickstart

```bash
pip install dataquality-agent

# 1. scaffold sample data + local config
dqagent init --dir ./demo

# 2. no-LLM detection (L0 rules + L1 statistical, no API key needed)
dqagent detect --dir ./demo

# 3. full patrol (assert → diagnose → remediate → approve), needs DEEPSEEK_API_KEY
dqagent run --dir ./demo
```

## Features

- **Tiered detection funnel** — L0 rules → L1 statistical → L2 semantic, scheduled as three staged tiers with table-level short-circuit and an L2 whitelist gate. [Read more →](https://wanghesong2019.github.io/dataquality-agent/docs/concepts/tiered-funnel)
- **Declarative L0 assertions** — declare `unique` / `not_null` / `null_rate` / `value_range` / `referential` checks in YAML; the framework compiles them into evidence-carrying detectors (`dqagent detect --assertions`).
- **Warehouse connectors** — `DuckDBAdapter` (reference) + `PostgresAdapter` (psycopg3); the kernel reads every warehouse through the one `WarehouseAdapter` interface.
- **Thin attribution** — a deterministic step assembles an evidence package (anomaly evidence + lineage + schema + similar cases), then a single LLM call turns it into a root-cause diagnosis.
- **CaseStore four-layer anti-noise retrieval** — past incidents are retrieved through fingerprint folding → prefilter → masking/bucketing → causal+utility rerank, so precision holds as the store grows. [Read more →](https://wanghesong2019.github.io/dataquality-agent/docs/concepts/casestore-retrieval)
- **Remediation + HITL + re-check** — Executor + Critic generate risk-graded fixes graded by **rollback-ability** (`reversible` / `reversible_side_effect` / `irreversible`); high-risk and irreversible fixes require human approval; every fix is re-checked in an isolated **sandbox** (apply → re-run detection → mark `resolved`). The agent never mutates production.
- **Read-only SQL guard** — every agent SQL goes through `SafeSQL` (SELECT-only, table whitelist, row cap).
- **Live dashboard** — `dqagent serve` serves a 7-beat interactive dashboard (lineage DAG · detect · attribute · remediate · approve · re-check · observability bill). [Read more →](https://wanghesong2019.github.io/dataquality-agent/docs/concepts/dashboard)
- **Evaluation harness** — quantified detection F1 / attribution accuracy / remediation success (reversible vs data-loss split) / end-to-end / cost-latency.

## Evaluation

On the bundled Olist benchmark (21 injected anomalies, `deepseek-chat` at temperature 0), the thin evidence-first agent is measured to beat the multi-agent supervisor it replaced:

| Metric | Thin agent | Supervisor (multi-agent) |
|---|---|---|
| Attribution accuracy | **1.000** | 0.750 |
| Tokens | **~85k** | ~228k |
| Latency | **~107s** | ~210s |
| LLM calls | **~67** | ~141 |
| Cost-normalized attribution | **~3.6× better** | — |

Detection F1 is **1.0** (deterministic; the same injector ground-truth gates CI). The thin agent is a *measured* choice, not a stylistic one — see [the philosophy](https://wanghesong2019.github.io/dataquality-agent/docs/philosophy). One caveat: these are benchmark numbers, not a universal claim.

Run the deterministic no-LLM gate locally: `pytest -q` (299 tests) — it runs the injector's ground-truth against detection on the bundled sample data.

## Project structure

```
src/dataquality_agent/
├── adapters/        # WarehouseAdapter protocol + DuckDBAdapter + PostgresAdapter
├── detection/       # Detector protocol + registry, L0→L1→L2 tiered funnel + declarative catalog
├── agents/          # inspect, thin diagnose, remediate, hitl, recheck, report
├── eval/            # metrics, judge, harness, trajectory
├── api/             # FastAPI app, PatrolRuntime + RunStore, wiring
├── data/            # warehouse builder, lineage, injector, sample
├── tools/           # SafeSQL read-only guard
├── rag/             # four-layer anti-noise retrieval (fold/prefilter/mask/rerank)
└── cli.py           # dqagent CLI (init/detect/run/eval)

app/                # dashboard SPA (index.html + JS/CSS)
website/            # Docusaurus docs site
```

## Contributing

Contributions are welcome — no PR is too small. The two lowest-friction ways in:

- **Add a check** — declare a `unique` / `not_null` / `null_rate` / `value_range` / `referential` assertion in YAML (no Python needed).
- **Add a warehouse adapter** — implement the four `WarehouseAdapter` primitives for a new engine (see the [support matrix](#warehouse-support) above).

See [CONTRIBUTING.md](CONTRIBUTING.md) for local setup, tests, and conventions; [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for community norms.

## Contributors

<a href="https://github.com/wanghesong2019/dataquality-agent/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=wanghesong2019/dataquality-agent" alt="Contributors" />
</a>

## License

[Apache License 2.0](LICENSE)
