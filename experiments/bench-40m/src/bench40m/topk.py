"""Streaming top-C over chunks, and recall@K after an exact re-rank computed from approximate scores alone.

Why recall needs no candidate ids: the re-rank scores candidates exactly, so an exact top-K cell survives iff it is
among the C candidates, i.e. iff its approximate score beats the C-th largest approximate score. Keeping the top
C_max approximate scores of a stream, the number of cells outside them that tie with the last kept score (coarse
codes tie a lot: thousands of cells share one sign-bit score), and the approximate scores of the exact top-K cells
is therefore enough for every C <= C_max (PLAN, disagreement 7).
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


def merge_top_scores_ties(
    top: np.ndarray, extra: int, new_scores: np.ndarray, c: int, sort: bool = True
) -> tuple[np.ndarray, int]:
    """merge_top_scores that also counts `extra`: cells outside the kept top-c whose score equals its smallest kept
    value. Equal scores that do not enter are counted instead of dropped, so expected_recall knows the full size of a
    tie at the boundary however long it runs. sort=False returns the kept scores unordered (a stream that merges
    often sorts only once, at the end); `top` may then be unordered too."""
    if len(top) >= c:
        b = top.min()
        extra += int((new_scores == b).sum())
        new_scores = new_scores[new_scores > b]
        if not len(new_scores):
            return top, extra
    else:
        b, extra = None, 0
    merged = np.concatenate([top, new_scores])
    if len(merged) <= c:
        return (np.sort(merged)[::-1] if sort else merged), 0
    part = np.partition(merged, len(merged) - c)
    kept, dropped = part[len(merged) - c :], part[: len(merged) - c]
    nb = kept.min()
    extra = (extra if nb == b else 0) + int((dropped == nb).sum())
    return (np.sort(kept)[::-1] if sort else kept), extra


def expected_recall(
    approx_at_exact: np.ndarray, approx_top: np.ndarray, k: int, c: int, n_total: int, extra_eq: int = 0
) -> float:
    """Expected recall@k after exactly re-ranking the c cells with the largest approximate scores.

    approx_at_exact: approximate scores of the exact top cells, in exact rank order (at least k of them).
    approx_top: the largest approximate scores over all n_total cells, descending, at least c of them (or all).
    extra_eq: cells outside approx_top whose score equals approx_top[-1] (merge_top_scores_ties).
    Ties at the threshold t = c-th largest approximate score are broken at random (a scan keeps whichever tied cells
    it meets first), so each tied cell is a candidate with probability (c - n_gt) / n_eq.
    """
    if c < 1:
        raise ValueError(f"c must be >= 1, got {c}")
    if len(approx_at_exact) < k:
        raise ValueError(f"need approximate scores of the exact top {k}, got {len(approx_at_exact)}")
    if c >= n_total:
        return 1.0
    if len(approx_top) < c:
        raise ValueError(f"need the top {c} approximate scores, got {len(approx_top)}")
    t = approx_top[c - 1]
    n_gt = int((approx_top > t).sum())
    n_eq = int((approx_top == t).sum()) + (extra_eq if t == approx_top[-1] else 0)
    a = approx_at_exact[:k]
    return float(((a > t).sum() + (a == t).sum() * (c - n_gt) / n_eq) / k)
