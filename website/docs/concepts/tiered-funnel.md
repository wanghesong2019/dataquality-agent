---
sidebar_position: 5
title: Tiered detection funnel
description: How L0 → L1 → L2 detection is scheduled, short-circuited, and gated to keep LLM calls cheap.
---

# Tiered detection funnel

Detection is a **three-tier funnel** — L0 rules → L1 statistics → L2 semantics — but the tiers are not three separate things. They are one **assertion** with three ways to compute its verdict. What changed in v0.4 is *how they are scheduled*: the three tiers now run as an explicit staged pipeline with table-level short-circuiting, instead of a flat "run every detector" loop.

## The three tiers

| Tier | Verdict by | Cost | Example |
|---|---|---|---|
| **L0 rules** | deterministic SQL | ~0 | `order_id` is unique; `price >= 0`; orphan FK |
| **L1 statistical** | baseline deviation | ~0 | row count drops 3σ below baseline; χ² distribution drift |
| **L2 semantic** | LLM reasoning | one LLM call per table | "delivered order missing delivery date" |

The governing principle is **determinism first**: *if a rule can decide it, don't use statistics; if statistics can decide it, don't use an LLM.* L2 is the expensive last resort, and it is only invoked under a whitelist gate.

```mermaid
%%{init: {"themeVariables": {"fontSize": "14px"}}}%%
flowchart TD
    A["table availability<br/>(L0 first step)"] --> B["L0 rule detectors"]
    B --> C["L1 statistical detectors"]
    C --> D["L2 semantic (LLM)"]
    A -. "table missing / empty" .-> X["skip the table's later tiers"]
    C -. "high-severity schema_drift" .-> D
```

## Table-level short-circuit

A table that is missing or empty would otherwise trigger a **cascade of secondary anomalies** — volume drops 100%, freshness stalls, every L0 assertion fails, L2 profiles all-null values. The funnel instead collapses all of that into a single root-cause anomaly:

- **`table_missing`** (table absent, or `describe_table` fails) → **fatal**: skip *every* tier for that table.
- **`empty_table`** (`COUNT(*) = 0`) → skip detail-level L0 assertions and L2 (calling an LLM on an empty table is pure waste), but **keep** L1 freshness/lineage — so "the table is empty" still surfaces as a business signal, not just a suppressed error.

Both are detected in the L0 first step (`check_table_availability`), which also supports an `allow_empty` whitelist for tables that are legitimately empty (log tables, staging).

## L2 is gated, not always-on

Semantic detection only runs when **both** conditions hold:

1. A `semantic_model` is configured (no LLM → no L2).
2. The table is in the **whitelist** (`dwd_orders`, `dwd_order_items`) **and** not in `fatal_tables` / `empty_tables` / `skip_l2_tables`.

A high-severity `schema_drift` — a *removed* column, not a merely *added* one — marks the table as `skip_l2_tables`, because feeding an LLM a broken schema produces garbage. And the evidence it sends is a **column profile** (cardinality / null-rate / min-max / `LIMIT 30` exemplars), whose size does not grow with the table — so the token cost stays bounded.

## Honest boundaries

- **Column-level short-circuit is deferred.** Today L1 and L2 both operate at *table* granularity (L1 checks a fixed set of metrics, L2 profiles a whole table), so there is no per-column L1/L2 to skip. Column-level short-circuiting lands when L1 becomes column-aware.
- **Grey-zone wake-up is a reserved interface.** The `grey_zone_tables` context slot is wired but unused — the plan is for L1 statistical *grey zones* (mild drift, e.g. 2σ–3σ) to wake L2 and ask "real anomaly or normal fluctuation?", but the threshold is uncalibrated, so it stays off rather than shipping an arbitrary cutoff.

The funnel records its own scheduling — `DetectionReport.stats` carries the number of fatal tables and skipped tables — so the dashboard funnel chart reflects *actual* short-circuit counts, not a cosmetic grouping by `layer` label.
