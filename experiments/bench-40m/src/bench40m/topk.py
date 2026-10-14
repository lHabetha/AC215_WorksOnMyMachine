"""Streaming top-C over chunks, and recall@K after an exact re-rank computed from approximate scores alone.

Why recall needs no candidate ids: the re-rank scores candidates exactly, so an exact top-K cell survives iff it is
among the C candidates, i.e. iff its approximate score beats the C-th largest approximate score. Keeping the top
C_max + 1 approximate scores of a stream (one extra to see whether a tie at rank C_max continues) and the
approximate scores of the exact top-K cells is therefore enough for every C <= C_max (PLAN, disagreement 7).
"""

import numpy as np


def merge_top(
    ids: np.ndarray, scores: np.ndarray, new_ids: np.ndarray, new_scores: np.ndarray, c: int
) -> tuple[np.ndarray, np.ndarray]:
    """Best c of (ids, scores) plus (new_ids, new_scores), sorted by score descending, ties broken by smaller id.
    New entries below the running c-th score are dropped before any sorting, so a full buffer costs one comparison
    per new score."""
    if len(scores) >= c:
        keep = new_scores >= scores[c - 1]
        new_ids, new_scores = new_ids[keep], new_scores[keep]
        if not len(new_ids):
            return ids, scores
    all_ids = np.concatenate([ids, new_ids])
    all_scores = np.concatenate([scores, new_scores])
    order = np.lexsort((all_ids, -all_scores))[:c]
    return all_ids[order], all_scores[order]


def merge_top_scores(scores: np.ndarray, new_scores: np.ndarray, c: int) -> np.ndarray:
    """Largest c values of scores and new_scores, sorted descending. Filters by the running c-th value first (amendment
    A2: 725 streams over 5.4 B cells); returns `scores` itself when nothing new gets in."""
    if len(scores) >= c:
        new_scores = new_scores[new_scores > scores[c - 1]]  # an equal value would not change the top-c multiset
        if not len(new_scores):
            return scores
    merged = np.concatenate([scores, new_scores])
    if len(merged) > c:
        merged = np.partition(merged, len(merged) - c)[len(merged) - c :]
    return np.sort(merged)[::-1]


def expected_recall(approx_at_exact: np.ndarray, approx_top: np.ndarray, k: int, c: int, n_total: int) -> float:
    """Expected recall@k after exactly re-ranking the c cells with the largest approximate scores.

    approx_at_exact: approximate scores of the exact top cells, in exact rank order (at least k of them).
    approx_top: the largest approximate scores over all n_total cells, descending; len >= c + 1 unless it holds all.
    Ties at the threshold t = c-th largest approximate score are broken at random (a scan keeps whichever tied cells
    it meets first), so each tied cell is a candidate with probability (c - n_gt) / n_eq.
    """
    if c < 1:
        raise ValueError(f"c must be >= 1, got {c}")
    if len(approx_at_exact) < k:
        raise ValueError(f"need approximate scores of the exact top {k}, got {len(approx_at_exact)}")
    if c >= n_total:
        return 1.0
    if len(approx_top) <= c and len(approx_top) < n_total:
        raise ValueError(f"need the top {c + 1} approximate scores, got {len(approx_top)}")
    t = approx_top[c - 1]
    if approx_top[-1] == t and len(approx_top) < n_total:
        raise ValueError(f"tie run at the threshold {t} reaches the end of approx_top; keep more scores")
    n_gt = int((approx_top > t).sum())
    n_eq = int((approx_top == t).sum())
    a = approx_at_exact[:k]
    return float(((a > t).sum() + (a == t).sum() * (c - n_gt) / n_eq) / k)
