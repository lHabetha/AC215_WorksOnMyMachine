"""Phase F3: clustered first pass (PLAN, Phase F addendum). Codes of a Phase E variant are stored in cluster order
in RAM; the valid-cell rank of each stored row lives in a cluster-ordered int64 file on the SSD (order-*.npy) and is
read only for the final candidates. FAISS's IVF is not used because its inverted lists keep an 8-byte id per vector
in RAM (43 GB here).

Every variant scores a stored row as a sum of per-byte lookups, score = sum_b lut[b, code[b]]:
4-bit PCA codes pack two components per byte (256 combinations), 8-bit codes one, sign bits eight. The LUTs use
bench40m.quant's reconstruction, so scores equal simulate.approx_scores up to float32 summation order.
"""

import time
from pathlib import Path

import numba
import numpy as np

from bench40m.chunks import prefetched
from bench40m.quant import encode, pack4, pack_signs, sign_luts
from earthgrep_index.layerview import LayerView

CHUNK = 1 << 20
HIST_BINS = 1 << 16
BOUND_EPS = 1e-4  # float32 LUT sums vs float64 bounds: stop only when the bound is clearly below the threshold


def encode_rows(f: np.ndarray, var: dict, basis: np.ndarray, ranges: dict) -> np.ndarray:
    """(n, nbytes) uint8 stored codes of de-quantised cells f."""
    if var["basis"] == "sign":
        return pack_signs(f)
    if var["basis"] != "pca" or var["bits"] not in (4, 8):
        raise ValueError(f"{var['name']}: the clustered scanner stores 4/8-bit PCA codes or sign bits")
    k = var["k"]
    codes = encode(f @ basis.astype(np.float32)[:, :k], ranges["pca_lo"][:k], ranges["pca_hi"][:k], var["bits"])
    return pack4(codes) if var["bits"] == 4 else codes


def _levels(var: dict, ranges: dict) -> np.ndarray:
    """(k, 2**b) reconstruction value of every code of every component."""
    k, levels = var["k"], 2 ** var["bits"] - 1
    lo, hi = ranges["pca_lo"][:k].astype(np.float32), ranges["pca_hi"][:k].astype(np.float32)
    codes = np.arange(levels + 1, dtype=np.float32)
    return lo[:, None] + (codes[None, :] + np.float32(0.5)) / np.float32(levels) * (hi - lo)[:, None]


def byte_luts(var: dict, q: np.ndarray, basis: np.ndarray, ranges: dict) -> np.ndarray:
    """(nbytes, 256) float32 lookup tables of one query for a variant's stored bytes."""
    if var["basis"] == "sign":
        return sign_luts(q)
    qp = (np.asarray(q, np.float32) @ basis.astype(np.float32)[:, : var["k"]]).astype(np.float32)
    rec = _levels(var, ranges) * qp[:, None]  # (k, 2**b): contribution of component j with code v
    if var["bits"] == 8:
        return rec.astype(np.float32)
    v = np.arange(256)
    return (rec[0::2][:, v & 15] + rec[1::2][:, v >> 4]).astype(np.float32)  # k is even for every 4-bit variant


@numba.njit(parallel=True, cache=True)
def lut_scores(codes: np.ndarray, lut: np.ndarray) -> np.ndarray:
    n, nb = codes.shape
    out = np.empty(n, np.float32)
    for r in numba.prange(n):
        s = np.float32(0.0)
        for b in range(nb):
            s += lut[b, codes[r, b]]
        out[r] = s
    return out


@numba.njit(parallel=True, cache=True)
def _hist(
    codes: np.ndarray,
    starts: np.ndarray,
    ends: np.ndarray,
    lut: np.ndarray,
    lo: float,
    width: float,
    nbins: int,
    nthreads: int,
) -> np.ndarray:
    hist = np.zeros((nthreads, nbins), np.int64)
    for i in numba.prange(len(starts)):
        th = numba.get_thread_id()
        for r in range(starts[i], ends[i]):
            s = np.float32(0.0)
            for b in range(codes.shape[1]):
                s += lut[b, codes[r, b]]
            hist[th, min(max(int((s - lo) / width), 0), nbins - 1)] += 1
    return hist.sum(axis=0)


@numba.njit(parallel=True, cache=True)
def _count(codes: np.ndarray, starts: np.ndarray, ends: np.ndarray, lut: np.ndarray, thr: float) -> np.ndarray:
    counts = np.zeros(len(starts), np.int64)
    for i in numba.prange(len(starts)):
        c = 0
        for r in range(starts[i], ends[i]):
            s = np.float32(0.0)
            for b in range(codes.shape[1]):
                s += lut[b, codes[r, b]]
            if s >= thr:
                c += 1
        counts[i] = c
    return counts


@numba.njit(parallel=True, cache=True)
def _collect(
    codes: np.ndarray,
    starts: np.ndarray,
    ends: np.ndarray,
    lut: np.ndarray,
    thr: float,
    base: np.ndarray,
    pos: np.ndarray,
    scores: np.ndarray,
) -> None:
    for i in numba.prange(len(starts)):
        w = base[i]
        for r in range(starts[i], ends[i]):
            s = np.float32(0.0)
            for b in range(codes.shape[1]):
                s += lut[b, codes[r, b]]
            if s >= thr:
                pos[w] = r
                scores[w] = s
                w += 1


def scan_top(
    codes: np.ndarray, starts: np.ndarray, ends: np.ndarray, lut: np.ndarray, c: int, block: int = 1 << 16
) -> tuple:
    """Top-c (positions, scores) over the rows [starts[i], ends[i]): a score histogram finds the c-th score's bin,
    then every row at or above that bin is collected and exactly partitioned. Ranges are cut into blocks of at most
    `block` rows first, so one huge cluster (or nprobe = 1) still uses every thread."""
    starts, ends = _blocks(np.asarray(starts, np.int64), np.asarray(ends, np.int64), block)
    n = int((ends - starts).sum())
    if n == 0:
        return np.empty(0, np.int64), np.empty(0, np.float32)
    bound = float(np.abs(lut).max(axis=1).sum()) + 1e-3
    width = 2 * bound / HIST_BINS
    hist = _hist(codes, starts, ends, lut, -bound, width, HIST_BINS, numba.get_num_threads())
    above = np.cumsum(hist[::-1])
    b = HIST_BINS - 1 - int(np.searchsorted(above, min(c, n)))
    thr = np.float32(-bound + b * width)
    counts = _count(codes, starts, ends, lut, thr)
    base = np.concatenate([[0], np.cumsum(counts)])
    pos = np.empty(int(base[-1]), np.int64)
    scores = np.empty(int(base[-1]), np.float32)
    _collect(codes, starts, ends, lut, thr, base[:-1], pos, scores)
    best = np.lexsort((pos, -scores))[:c]
    if len(best) != min(c, n):  # histogram and collect disagree: never return a short list silently
        raise AssertionError(f"scan_top returned {len(best)} of {min(c, n)}")
    return pos[best], scores[best]


def _blocks(starts: np.ndarray, ends: np.ndarray, block: int) -> tuple[np.ndarray, np.ndarray]:
    n = np.maximum(ends - starts, 0)
    pieces = np.maximum(-(-n // block), 1)
    s = np.repeat(starts, pieces) + np.concatenate([np.arange(p) for p in pieces]) * block
    e = np.minimum(s + block, np.repeat(ends, pieces))
    return np.ascontiguousarray(s), np.ascontiguousarray(e)


@numba.njit(cache=True)
def _scatter_rows(codes: np.ndarray, assign: np.ndarray, nxt: np.ndarray, out: np.ndarray) -> None:
    for r in range(codes.shape[0]):
        for m in range(assign.shape[1]):
            c = assign[r, m]
            out[nxt[c]] = codes[r]
            nxt[c] += 1


def _decoded(codes: np.ndarray, var: dict, ranges: dict) -> np.ndarray:
    """Stored rows -> the vectors their LUT scores are dot products with (PCA components, or +-1 signs)."""
    if var["basis"] == "sign":
        return np.unpackbits(codes, axis=1, bitorder="little").astype(np.float32) * 2 - 1
    lev = _levels(var, ranges)
    k = var["k"]
    if var["bits"] == 4:
        c = np.empty((codes.shape[0], codes.shape[1] * 2), np.uint8)
        c[:, 0::2], c[:, 1::2] = codes & 15, codes >> 4
        codes = c[:, :k]
    return lev[np.arange(k), codes]


@numba.njit(inline="always")
def _code_value(codes: np.ndarray, r: int, j: int, lev: np.ndarray, mode: int) -> np.float32:
    """Decoded component j of stored row r: mode 0 = 4-bit PCA (even component in the low nibble), 1 = 8-bit PCA,
    2 = sign bits (bit j of byte j // 8, little bit order), as in _decoded."""
    if mode == 0:
        return lev[j, (codes[r, j >> 1] >> ((j & 1) * 4)) & 15]
    if mode == 1:
        return lev[j, codes[r, j]]
    return lev[j, (codes[r, j >> 3] >> (j & 7)) & 1]


@numba.njit(parallel=True, cache=True)
def _bounds_kernel(codes: np.ndarray, offsets: np.ndarray, lev: np.ndarray, mode: int) -> tuple:
    n, dim = len(offsets) - 1, lev.shape[0]
    mu = np.zeros((n, dim), np.float32)
    radius = np.zeros(n, np.float32)
    for c in numba.prange(n):
        a, b = offsets[c], offsets[c + 1]
        if b <= a:
            continue
        acc = np.zeros(dim, np.float64)
        for r in range(a, b):
            for j in range(dim):
                acc[j] += _code_value(codes, r, j, lev, mode)
        for j in range(dim):
            mu[c, j] = np.float32(acc[j] / (b - a))
        best = 0.0
        for r in range(a, b):
            s = 0.0
            for j in range(dim):
                d = _code_value(codes, r, j, lev, mode) - mu[c, j]
                s += d * d
            best = max(best, s)
        # rounded outward: the bound must never fall below a row's distance (float32 can land 1 ULP short)
        radius[c] = np.nextafter(np.float32(np.sqrt(best)), np.float32(np.inf))
    return mu, radius


def cluster_bounds(codes: np.ndarray, offsets: np.ndarray, var: dict, ranges: dict) -> tuple[np.ndarray, np.ndarray]:
    """Per cluster the decoded-space mean and radius (max distance to the mean) for the radius bound; a numba
    kernel over clusters (a numpy decode per cluster held the GIL: ~20 min at l40 for 16,384 clusters)."""
    if var["basis"] == "sign":
        lev, mode = np.tile(np.array([-1.0, 1.0], np.float32), (64, 1)), 2
    else:
        lev, mode = _levels(var, ranges).astype(np.float32), 0 if var["bits"] == 4 else 1
    return _bounds_kernel(codes, np.asarray(offsets, np.int64), lev, mode)


def build_ivf(
    layer: LayerView,
    var: dict,
    basis: np.ndarray,
    ranges: dict,
    centroids: np.ndarray,
    assignments: np.ndarray,
    offsets: np.ndarray,
    order_path: Path,
) -> dict:
    """Codes in cluster order (the order of clusters.cluster_order: ranks ascending inside a cluster), plus per
    cluster the mean and radius of its decoded rows for the radius bound."""
    m = assignments.shape[1]
    order = np.load(order_path, mmap_mode="r")
    if len(order) != int(offsets[-1]):
        raise ValueError(f"{order_path}: order has {len(order)} entries, the offsets {int(offsets[-1])}")
    nbytes = encode_rows(np.zeros((1, 64), np.float32), var, basis, ranges).shape[1]
    codes = np.empty((int(offsets[-1]), nbytes), np.uint8)
    nxt, pos = offsets[:-1].astype(np.int64).copy(), 0
    t0 = time.time()
    for enc in prefetched(layer, lambda f: encode_rows(f, var, basis, ranges), depth=16, threads=16):
        _scatter_rows(enc, np.asarray(assignments[pos : pos + len(enc)]), nxt, codes)
        pos += len(enc)
    if pos != len(assignments):
        raise ValueError(f"encoded {pos} cells, {len(assignments)} are assigned")
    t1 = time.time()
    mu, radius = cluster_bounds(codes, offsets, var, ranges)
    return {
        "var": var,
        "basis": basis,
        "ranges": ranges,
        "codes": codes,
        "offsets": offsets,
        "m": m,
        "centroids": centroids.astype(np.float32),
        "order": order,
        "mu": mu,
        "radius": radius,
        "build_s": round(t1 - t0, 1),
        "bound_s": round(time.time() - t1, 1),
    }


def _ranks(ivf: dict, positions: np.ndarray, scores: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray, float]:
    """Positions -> valid-cell ranks via the order file on the SSD (sorted reads); variant b: drop repeats."""
    t0 = time.time()
    order = np.argsort(positions)
    ranks = np.empty(len(positions), np.int64)
    ranks[order] = ivf["order"][positions[order]]
    if ivf["m"] > 1:
        keep = np.sort(np.unique(ranks, return_index=True)[1])  # first = best (positions came sorted by score)
        ranks, scores = ranks[keep], scores[keep]
    return ranks[:c], scores[:c], time.time() - t0


def ivf_search(ivf: dict, q: np.ndarray, nprobe: int, c: int) -> tuple[np.ndarray, np.ndarray, dict]:
    """Top-c (ranks, approximate scores) over the nprobe clusters whose centroids score highest."""
    t0 = time.time()
    cs = ivf["centroids"] @ np.asarray(q, np.float32)
    probe = np.argpartition(-cs, min(nprobe, len(cs)) - 1)[:nprobe]
    lut = byte_luts(ivf["var"], q, ivf["basis"], ivf["ranges"])
    t1 = time.time()
    starts, ends = ivf["offsets"][probe], ivf["offsets"][probe + 1]
    positions, scores = scan_top(ivf["codes"], starts, ends, lut, c * ivf["m"])
    t2 = time.time()
    ranks, scores, lookup_s = _ranks(ivf, positions, scores, c)
    info = {
        "clusters_probed": len(probe),
        "cells_scanned": int((ends - starts).sum()),
        "centroid_s": round(t1 - t0, 5),
        "scan_s": round(t2 - t1, 5),
        "lookup_s": round(lookup_s, 5),
    }
    return ranks, scores, info


def ivf_search_bounded(ivf: dict, q: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray, dict]:
    """Variant c: clusters in descending upper bound q'.mu + |q'| r (decoded space, Cauchy-Schwarz); stop once the
    next cluster's bound is below the current c-th score. Returns the same top-c as scanning every cluster."""
    t0 = time.time()
    var = ivf["var"]
    qd = (
        np.asarray(q, np.float64) if var["basis"] == "sign" else np.asarray(q, np.float64) @ ivf["basis"][:, : var["k"]]
    )
    ub = ivf["mu"].astype(np.float64) @ qd + np.linalg.norm(qd) * ivf["radius"]
    sizes = np.diff(ivf["offsets"])
    ub[sizes == 0] = -np.inf
    order = np.argsort(-ub)
    lut = byte_luts(var, q, ivf["basis"], ivf["ranges"])
    want = c * ivf["m"]
    best_p, best_s = np.empty(0, np.int64), np.empty(0, np.float32)
    done, batch, scanned = 0, 1, 0
    while done < len(order) and np.isfinite(ub[order[done]]):
        if len(best_s) >= want and ub[order[done]] < best_s[want - 1] - BOUND_EPS:
            break
        sel = order[done : done + batch]
        starts, ends = ivf["offsets"][sel], ivf["offsets"][sel + 1]
        p, s = scan_top(ivf["codes"], starts, ends, lut, want)
        allp, alls = np.concatenate([best_p, p]), np.concatenate([best_s, s])
        keep = np.lexsort((allp, -alls))[:want]
        best_p, best_s = allp[keep], alls[keep]
        scanned += int((ends - starts).sum())
        done += len(sel)
        batch *= 2
    t1 = time.time()
    ranks, scores, lookup_s = _ranks(ivf, best_p, best_s, c)
    info = {
        "clusters_scanned": done,
        "cells_scanned": scanned,
        "scan_s": round(t1 - t0, 5),
        "lookup_s": round(lookup_s, 5),
    }
    return ranks, scores, info
