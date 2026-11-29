# 四层防噪 v4 — 评测消融计划（P2）

> 目标：兑现 spec §7 验收口径——在对抗噪声 + 跨 schema + OOD 三路评测上，用分层指标证明四层各层的贡献，产出面试可引用的数字。

**Spec:** `docs/superpowers/specs/2026-11-29-casestore-four-layer-v4.md`（§5 评测重设计、§7 验收口径）

## 三条评测臂

| 臂 | 数据 | 验证的层 | 关键指标 |
|---|---|---|---|
| A. 结构化对抗噪声 | `noise.py`（DQAgent 自建，带 type/table/column/dynamics/lineage） | 层2 type 硬过滤 + 血缘回退、层1 折叠、层4 重排 | NPR、Oracle Recall、P@K 保留率 |
| B. DiagDBench 跨 schema | TPC-H+TPC-DS 建库 / IMDB 当 query（Leave-One-Schema-Out） | 层3 掩码 | 掩码 vs 不掩码 P@K |
| C. DiagDBench Open-Set OOD | 5000 manual 建库 / 1940 incident 当 OOD query | min_raw_sim 门控 | FRR / TRR |

## 分层指标定义（新增 `src/dataquality_agent/eval/` 下纯函数，TDD）

- `noise_pruning_rate(noise_ids, candidate_ids) -> float`：被 prefilter 剪掉的噪声 / 注入总噪声（层2 剪枝效能）。
- `oracle_recall(candidate_ids, relevant_ids, queries) -> float`：过滤后候选池仍含 ≥1 条真相关的 query 比例（层2 不误杀）。
- `retention_rate(p_at_k_noisy, p_at_k_clean) -> float`：噪声下 P@K / 干净集 P@K（排序抗噪）。
- `margin(top_true_sim, top_noise_sim) -> float`：Top-1 真相关 vs Top-1 假噪声的相似度差（层3 区分度）。

## 任务拆解

### Task 1: 分层指标纯函数（TDD）
- 新增 `src/dataquality_agent/eval/noise_metrics.py`（四个纯函数）。
- 测试 `tests/test_noise_metrics.py`。

### Task 2: 噪声硬负样本生成器
- 扩展 `noise.py`：新增 `generate_hard_negatives(cases, schema, lineage, mode)`，支持三类：
  1. `same_table_diff_type`（同表异因 → 验层2 type 硬过滤）
  2. `same_type_cross_lineage`（同 type 跨血缘 → 验层2 血缘回退）
  3. `same_type_diff_bucket`（同 type 不同偏离 → 验层3 bucket_probe）
- 测试：生成的硬负样本携带预期标签（type/table/lineage/bucket），且不与正样本全同。

### Task 3: 噪声消融评测脚本（臂 A）
- 新增 `scripts/eval_noise_ablation.py`：
  - 用真实 DQAgent 案例（`cases.py::CASES`）做正样本，leave-one-out query。
  - 按 10×/100×/1000× 注入三类硬负样本。
  - 对比「裸检索」vs「四层（prefilter + mask + rerank）」的 P@K / NPR / Oracle Recall / 保留率。
- 输出分层消融表。

### Task 4: DiagDBench 跨 schema + OOD 评测脚本（臂 B/C）
- 扩展 `scripts/eval_diagdbench_honest.py` 或新增：Leave-One-Schema-Out（按 `schema` 字段分组）+ 掩码 vs 不掩码。
- OOD：1940 incident 当 query、5000 manual 建库，测 min_raw_sim 的 FRR/TRR。

## 验收（对齐 spec §7）

- 臂 A：100× 噪声下 NPR > 90%、Oracle Recall = 100%、四层 P@K 保留率 > 80%（裸 < 30%）。
- 臂 B：掩码后跨 schema P@K ≥ 不掩码。
- 臂 C：ID FRR < 5%、OOD TRR 显著高于随机。
