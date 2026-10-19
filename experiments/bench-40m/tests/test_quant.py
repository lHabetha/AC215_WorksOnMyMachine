import faiss
import numpy as np
import pytest

from bench40m.quant import decode, encode, fit_ranges, pack4, pack_signs, sign_scores, unpack4

QT = {4: faiss.ScalarQuantizer.QT_4bit, 6: faiss.ScalarQuantizer.QT_6bit, 8: faiss.ScalarQuantizer.QT_8bit}


def _faiss_sq(lo, hi, bits):
    sq = faiss.ScalarQuantizer(len(lo), QT[bits])
    sq.trained = faiss.Float32Vector()
    faiss.copy_array_to_vector(np.r_[lo, hi - lo].astype(np.float32), sq.trained)
    return sq


def _data(n=2000, d=10, seed=0):
    rng = np.random.default_rng(seed)
    y = (rng.standard_normal((n, d)) * np.logspace(0, -2, d)).astype(np.float32)  # components ~100x apart, as after PCA
    lo, hi = fit_ranges(y, q=0.01)
    return y, lo, hi


def test_fit_ranges_are_per_component_quantiles():
    y, lo, hi = _data()
    np.testing.assert_allclose(lo, np.quantile(y, 0.01, axis=0), rtol=1e-6)
    np.testing.assert_allclose(hi, np.quantile(y, 0.99, axis=0), rtol=1e-6)


@pytest.mark.parametrize("bits", [4, 5, 6, 8])
def test_encode_decode_error_bound(bits):
    y, lo, hi = _data()
    inside = (y >= lo) & (y <= hi)
    err = np.abs(decode(encode(y, lo, hi, bits), lo, hi, bits) - y)
    step = (hi - lo) / (2**bits - 1)
    assert (err[inside] <= np.broadcast_to(step, y.shape)[inside] * (1 + 1e-5)).all()
    assert encode(y, lo, hi, bits).max() <= 2**bits - 1


@pytest.mark.parametrize("bits", [4, 6, 8])
def test_codes_match_faiss_sq(bits):
    y, lo, hi = _data(d=8)
    sq = _faiss_sq(lo, hi, bits)
    ours = encode(y, lo, hi, bits)
    if bits == 8:
        np.testing.assert_array_equal(ours, sq.compute_codes(y))
    if bits == 4:
        np.testing.assert_array_equal(pack4(ours), sq.compute_codes(y))
    np.testing.assert_allclose(decode(ours, lo, hi, bits), sq.decode(sq.compute_codes(y)), atol=1e-6)


@pytest.mark.parametrize("d", [7, 8])
def test_pack4_roundtrip(d):
    codes = np.random.default_rng(1).integers(0, 16, size=(50, d), dtype=np.uint8)
    np.testing.assert_array_equal(unpack4(pack4(codes), d), codes)
    assert pack4(codes).shape == (50, (d + 1) // 2)


def test_sign_scores_match_dense():
    rng = np.random.default_rng(2)
    x = rng.standard_normal((300, 64)).astype(np.float32)
    q = rng.standard_normal(64).astype(np.float32)
    packed = pack_signs(x)
    assert packed.shape == (300, 8)
    np.testing.assert_allclose(sign_scores(packed, q), np.where(x > 0, 1.0, -1.0) @ q, rtol=1e-5, atol=1e-5)
