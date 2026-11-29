"""噪声消融分层指标：体现四层各层贡献（而非单看整体 P@K）。

对齐 spec §5.3：NPR（层2 剪枝效能）、Oracle Recall（层2 不误杀）、P@K 保留率（排序抗噪）、
ΔMargin（层3 区分度）。均为纯函数。
"""


def noise_pruning_rate(noise_ids, candidate_ids) -> float:
    """层2 剪枝效能：被 prefilter 剪掉的噪声比例 = 1 - (候选集残留噪声 / 注入总噪声)。"""
    noise = set(noise_ids)
    if not noise:
        return 0.0
    retained = noise & set(candidate_ids)
    return 1.0 - len(retained) / len(noise)


def oracle_recall(candidate_idss: list, relevant_idss: list) -> float:
    """层2 不误杀：过滤后候选池仍含 ≥1 条真相关的 query 比例（应 =1.0）。"""
    if not candidate_idss:
        return 0.0
    hits = sum(1 for cand, rel in zip(candidate_idss, relevant_idss) if set(cand) & set(rel))
    return hits / len(candidate_idss)


def retention_rate(p_at_k_noisy: float, p_at_k_clean: float) -> float:
    """排序抗噪：噪声下 P@K / 干净集 P@K（clean=0 时返回 0 防除零）。"""
    if p_at_k_clean == 0:
        return 0.0
    return p_at_k_noisy / p_at_k_clean


def margin(top_true_sim: float, top_noise_sim: float) -> float:
    """层3 区分度：Top-1 真相关 vs Top-1 假噪声的相似度差（正 = 真相关更近）。"""
    return top_true_sim - top_noise_sim
