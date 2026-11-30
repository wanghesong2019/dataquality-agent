---
sidebar_position: 7
title: Interactive dashboard
description: The seven-beat patrol dashboard — lineage DAG, funnel, attribution, remediation, approval, sandbox re-check, and a cost bill.
---

# Interactive dashboard

`dqagent serve` starts a **seven-beat interactive dashboard** that makes the whole pipeline — detection, attribution, remediation, and its safety gates — visible and clickable, rather than a terminal dump.

```mermaid
%%{init: {"themeVariables": {"fontSize": "13px"}}}%%
flowchart LR
    A["1 · lineage DAG<br/>(five layers)"] --> B["2 · detection funnel<br/>(L0/L1/L2 + evidence)"]
    B --> C["3 · attribution<br/>(root cause + confidence)"]
    C --> D["4 · remediation<br/>(reversibility-graded)"]
    D --> E["5 · approval<br/>(HITL pause)"]
    E --> F["6 · sandbox re-check<br/>(resolved?)"]
    F --> G["7 · observability bill<br/>(cost + span tree)"]
```

## The seven beats

1. **Lineage DAG** — the five-layer warehouse (`ODS → DWD → DIM → DWS → ADS`) rendered per-layer, with injected-fault tables highlighted.
2. **Detection funnel** — anomalies grouped by layer (L0/L1/L2), each card inline-expanding its `evidence` (SQL + offending rows + expected vs actual).
3. **Attribution** — each anomaly's root cause and confidence, from the thin agent.
4. **Remediation** — a proposed fix, graded by **reversibility** (`reversible` / `reversible·side-effect` / `irreversible`).
5. **Approval** — a human-in-the-loop pause for high-risk fixes.
6. **Sandbox re-check** — the fix applied to an isolated copy and re-detected; the card marks `resolved` only if the anomaly actually cleared.
7. **Observability bill** — per-run token/RMB cost and the span tree, so the dashboard is also the observability surface.

## The point of it

The dashboard is not a demo garnish — it is the **"propose, never execute"** contract made visible. Every beat renders a real piece of the pipeline's state, and the cost bill makes the "LLM is expensive, so gate it" design decision *auditable* rather than asserted.

To run it:

```bash
pip install dataquality-agent
dqagent init --dir ./demo
dqagent serve --dir ./demo          # → http://localhost:8000
```

See [Deploy](/docs/how-to/deploy) for running it behind a reverse proxy.
