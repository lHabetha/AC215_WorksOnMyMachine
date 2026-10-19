"""Scalar quantisation codecs for the compressed first pass (PLAN Task 10).

b-bit codes follow FAISS's ScalarQuantizer exactly (non-uniform = one range per component, measured against
faiss 1.15.1 in tests/test_quant.py), so the simulated recall at 4/6/8 bits is the recall of real FAISS search:
    code = floor(clip((y - lo) / (hi - lo), 0, 1) * (2**b - 1)),   y' = lo + (code + 0.5) / (2**b - 1) * (hi - lo)
5 bits uses the same rule (FAISS has no 5-bit codec). Ranges are per-component quantiles of a fixed sample: after
PCA the components differ ~100x in variance, so one shared range would waste most levels on the small ones.
Sign bits: bit j of byte i is x[8i + j] > 0; a float query scores them asymmetrically (q . sign(x)), which FAISS's
binary indexes (symmetric Hamming only) cannot do, hence the numba kernel.
"""

import numba
import numpy as np


def fit_ranges(sample: np.ndarray, q: float = 0.001) -> tuple[np.ndarray, np.ndarray]:
    """Per-component (lo, hi) at quantiles q and 1 - q: robust to the few extreme cells a min/max range would chase."""
    s = np.asarray(sample, np.float64)
    return np.quantile(s, q, axis=0).astype(np.float32), np.quantile(s, 1 - q, axis=0).astype(np.float32)


def encode(y: np.ndarray, lo: np.ndarray, hi: np.ndarray, bits: int) -> np.ndarray:
    """uint8 codes, one per component (unpacked). float32 arithmetic, as FAISS, so boundary cases agree."""
    levels = np.float32(2**bits - 1)
    t = (np.asarray(y, np.float32) - lo) / (hi - lo).astype(np.float32)
    np.clip(t, 0, 1, out=t)
    return np.floor(t * levels).astype(np.uint8)


def decode(codes: np.ndarray, lo: np.ndarray, hi: np.ndarray, bits: int) -> np.ndarray:
    levels = np.float32(2**bits - 1)
    return lo + (codes.astype(np.float32) + np.float32(0.5)) / levels * (hi - lo).astype(np.float32)


def pack4(codes: np.ndarray) -> np.ndarray:
    """Two 4-bit codes per byte, even component in the low nibble (FAISS QT_4bit layout); odd d pads with 0."""
    n, d = codes.shape
    padded = np.zeros((n, d + d % 2), np.uint8)
    padded[:, :d] = codes
    return padded[:, 0::2] | (padded[:, 1::2] << 4)


def unpack4(packed: np.ndarray, d: int) -> np.ndarray:
    out = np.empty((packed.shape[0], packed.shape[1] * 2), np.uint8)
    out[:, 0::2], out[:, 1::2] = packed & 0x0F, packed >> 4
    return out[:, :d]


def pack_signs(x: np.ndarray) -> np.ndarray:
    """(n, 64) -> (n, 8) uint8: bit j of byte i is x[:, 8i + j] > 0."""
    n = x.shape[0]
    return np.packbits((np.asarray(x) > 0).reshape(n, 8, 8), axis=2, bitorder="little").reshape(n, 8)


def sign_luts(q: np.ndarray) -> np.ndarray:
    """(8, 256) float32: lut[i, v] = sum_j q[8i + j] * (+1 if bit j of v else -1)."""
    bits = np.unpackbits(np.arange(256, dtype=np.uint8)[:, None], axis=1, bitorder="little").astype(np.float32)
    signs = 2 * bits - 1  # (256, 8)
    return (signs @ np.asarray(q, np.float32).reshape(8, 8).T).T.astype(np.float32)


@numba.njit(parallel=True, cache=True)
def _lut_scores(packed: np.ndarray, lut: np.ndarray) -> np.ndarray:
    n = packed.shape[0]
    out = np.empty(n, np.float32)
    for r in numba.prange(n):
        s = np.float32(0.0)
        for i in range(8):
            s += lut[i, packed[r, i]]
        out[r] = s
    return out


def sign_scores(packed: np.ndarray, q: np.ndarray) -> np.ndarray:
    """q . sign(x) for every packed row."""
    return _lut_scores(np.ascontiguousarray(packed), sign_luts(q))
