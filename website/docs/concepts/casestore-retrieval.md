---
sidebar_position: 6
title: CaseStore retrieval (four-layer anti-noise)
description: How past incidents are retrieved for attribution — four layers that keep precision high as the store grows to hundreds of thousands of cases.
---

# CaseStore retrieval (four-layer anti-noise)

Attribution answers "why did this fail?" — and one of its strongest signals is *"this looks like a past incident"*. The **CaseStore** is the memory of those past incidents, retrieved by similarity to the current anomaly. The hard part is that a production store grows to hundreds of thousands of cases, and a naive text search over that store returns noise. The CaseStore is therefore a **four-layer anti-noise retrieval** pipeline, where each layer removes a specific kind of noise.

```mermaid
%%{init: {"themeVariables": {"fontSize": "14px"}}}%%
flowchart LR
    Q["anomaly<br/>query"] --> L2["Layer 2<br/>prefilter<br/>(type/dynamics + lineage)"]
    L2 --> L3["Layer 3<br/>mask + bucket<br/>structured query"]
    L3 --> R["retriever<br/>BM25 + embedding → RRF"]
    R --> L4["Layer 4<br/>causal check + utility rerank"]
    L1["Layer 1<br/>fingerprint folding<br/>(at index time)"] -.-> R
```

## The four layers

| Layer | Removes | Mechanism |
|---|---|---|
| **1. Fingerprint folding** | near-duplicate alerts (a table down for 7 days fires 7 identical alerts) | `canonical_key` folds same-signature cases into one + a `verified_count` |
| **2. Prefilter** | cross-type noise | hard filter on assertion `type` + `dynamics`, then lineage-tier fallback (neighbor → same layer → global) |
| **3. Structured query + masking** | business-name over-fitting | `mask_tokens` normalizes table/column names to placeholders; probe features are bucketed (`mild/moderate/extreme`) |
| **4. Causal check + utility rerank** | causally-impossible cases | penalty when a candidate's table is not an upstream ancestor; boost for `verified_resolved` / high `verified_count` |

The retrieval backbone is BM25 + an embedding scored with Reciprocal Rank Fusion, plus a **raw-cosine OOD gate** (`min_raw_sim`): if the best raw similarity is below threshold, return nothing and fall back to zero-shot diagnosis. The gate is deliberately on the *raw cosine*, not the RRF rank — RRF is rank-only, so its #1 score is constant and would never reject anything.

## The leak you must not ship

A retrieval query describes the *symptom* and asks the store *"which root cause explains this?"* — so the query may carry only **observable** signals (assertion `type`, table, column, probe features, dynamics), never the **root cause** (the answer). Early versions put `root_causes` on the query and filtered by it, which made precision look perfect (1.0) by circularity: the filter used the same label the evaluation scored against.

The fix is a hard naming rule: `anomaly_type` (observable) vs `root_cause` (diagnosis, answer). The query carries `anomaly_type`; the stored case carries both — and `root_cause` enters the *fingerprint* (`canonical_key`), so "same symptom, different root cause" cases (last month's OOM vs this month's schema change) are **not** merged away.

## Evaluation

Two benchmarks, two claims:

**Synthetic structured benchmark** (DQAgent's own `noise.py` — cases carry the structured signals the prefilter needs) — the layer-2 claim:

| Metric | Bare | Four-layer |
|---|---|---|
| P@3 (clean) | 0.25 | **1.00** |
| Noise pruning rate (NPR) | — | **1.00** |
| Oracle recall | — | **1.00** |

Bare retrieval over-fits the table name (a high-IDF rare token) and ranks "same table, different type" above "same type, different table"; the type filter aligns retrieval back to *symptom mechanism*.

**DiagDBench** (6,940 real labeled DB-diagnosis cases, 17 root-cause classes) — the backbone + OOD claim:

- Honest baseline (symptom text → same root cause): P@K **0.57**.
- Open-set OOD rejection (`min_raw_sim = 0.40`): ID false-reject **2.7%**, OOD detected **98.3%**.

A key honest boundary: DiagDBench validates **layer 3** (the text-retrieval backbone) and the OOD gate, but it *cannot* validate layer 2 — its samples carry a root-cause label but no observable assertion type, so filtering on the label would be the leak again. Layer 2's evidence comes from the structured benchmark, where the observable `type` actually exists. Masking is also a no-op on DiagDBench's free-form symptom text (its signal is the symptom words, not table names) — masking matters for *structured* queries, which is exactly what it is for.
