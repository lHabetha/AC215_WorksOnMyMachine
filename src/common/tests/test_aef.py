import numpy as np
import pytest

from earthgrep.aef import MASKED, dequantise, quantise, s3_to_https, tile_url, unit_vectors


def test_dequantise_matches_readme_formula():
    v = np.array([-127, -1, 0, 1, 64, 127], dtype=np.int8)
    expected = ((v.astype(np.float32) / 127.5) ** 2) * np.sign(v)
    np.testing.assert_allclose(dequantise(v), expected)


def test_quantise_roundtrip_is_exact_on_int8_grid():
    v = np.arange(-127, 128, dtype=np.int8)
    np.testing.assert_array_equal(quantise(dequantise(v)), v)


def test_quantise_never_emits_masked_value():
    assert quantise(np.array([-1.5, -1.0])).min() > MASKED


def test_unit_vectors_normalises_and_zeroes_masked():
    rng = np.random.default_rng(0)
    data = rng.integers(-127, 128, size=(64, 2, 3), dtype=np.int8)
    data[:, 1, 2] = MASKED
    emb = unit_vectors(data)
    assert emb.shape == (6, 64)
    norms = np.linalg.norm(emb, axis=1)
    np.testing.assert_allclose(norms[:5], 1, atol=1e-5)
    assert norms[5] == 0


def test_s3_to_https():
    p = "s3://us-west-2.opendata.source.coop/tge-labs/aef/v1/annual/2024/10N/x.tiff"
    assert s3_to_https(p) == "https://data.source.coop/tge-labs/aef/v1/annual/2024/10N/x.tiff"
    with pytest.raises(ValueError, match="unexpected tile path"):
        s3_to_https("gs://alphaearth_foundations/x.tiff")


def test_tile_url_maps_both_mirrors():
    s3 = "s3://us-west-2.opendata.source.coop/tge-labs/aef/v1/annual/2024/10N/x.tiff"
    gs = "gs://alphaearth_foundations/satellite_embedding/v1/annual/2024/10N/x.tiff"
    assert tile_url(s3) == "https://data.source.coop/tge-labs/aef/v1/annual/2024/10N/x.tiff"
    assert (
        tile_url(gs)
        == "https://storage.googleapis.com/alphaearth_foundations/satellite_embedding/v1/annual/2024/10N/x.tiff"
    )
    with pytest.raises(ValueError, match="unexpected tile path"):
        tile_url("http://x/y.tiff")


def test_decode_is_dequantise_then_normalise():
    from earthgrep.aef import DECODE_LUT, decode, dequantise

    codes = np.arange(256, dtype=np.uint8).view(np.int8)
    assert np.array_equal(DECODE_LUT, dequantise(codes))
    rng = np.random.default_rng(0)
    v = rng.integers(-127, 128, size=(50, 64), dtype=np.int8)
    v[3] = -128  # masked
    f = dequantise(v)
    expected = f / np.linalg.norm(f, axis=1, keepdims=True)
    got = decode(v)
    assert got.dtype == np.float32
    assert (got[3] == 0).all()
    keep = np.arange(50) != 3
    np.testing.assert_allclose(got[keep], expected[keep], rtol=0, atol=1e-6)
    np.testing.assert_allclose(np.linalg.norm(got[keep], axis=1), 1, atol=1e-6)
    assert np.array_equal(decode(v[7]), got[7])  # a single row decodes to the same numbers as in a batch
