from pathlib import Path

import numpy as np
import pytest

from earthgrep.aef import MASKED, quantise
from earthgrep.features import FeatureBuilder, dequant
from earthgrep.layers import TileMeta, list_tiles, write_tile
from earthgrep.testing import unit

TF80 = (80.0, 0.0, 600_160.0, 0.0, 80.0, 3_920_000.0)  # south-up, like AEF


def _tile(root, level, size, data):
    tf = (float(level), 0.0, TF80[2], 0.0, float(level), TF80[5])
    meta = TileMeta("t", 2024, level, 32610, "10N", tf, size, size, size * size, "syn")
    write_tile(root / f"l{level}", meta, data)
    return meta


@pytest.fixture
def layers(tmp_path):
    rng = np.random.default_rng(0)
    fine = unit(rng.normal(size=(16, 16, 64)))
    base = unit(fine.reshape(8, 2, 8, 2, 64).mean(axis=(1, 3)))
    coarse = unit(base.reshape(2, 4, 2, 4, 64).mean(axis=(1, 3)))
    q40, q80 = quantise(fine), quantise(base)
    q80[0, 0] = MASKED
    _tile(tmp_path, 40, 16, q40)
    _tile(tmp_path, 80, 8, q80)
    _tile(tmp_path, 320, 2, quantise(coarse))
    return tmp_path, q40, q80


def test_blocks_and_alignment(layers):
    root, q40, q80 = layers
    fb = FeatureBuilder(root, ["l80", "l320", "n3", "l40sd"])
    (meta,) = list_tiles(root / "l80")
    x, valid = fb.tile(meta)
    assert x.shape == (64, 256)
    assert not valid[0]
    np.testing.assert_allclose(x[9, :64], dequant(q80[1, 1]))  # cell itself
    np.testing.assert_allclose(x[9, 64:128], x[0, 64:128])  # cells (1,1) and (0,0) share the l320 parent
    assert not np.allclose(x[9, 64:128], x[63, 64:128])  # (7,7) has another parent
    kids = dequant(q40[2:4, 2:4].reshape(4, 64))
    np.testing.assert_allclose(x[9, 192:], kids.std(axis=0), atol=1e-6)  # l40 children of (1,1)


def test_neighbourhood_skips_masked_cells(layers):
    root, _, q80 = layers
    fb = FeatureBuilder(root, ["n3"])
    x, _ = fb.tile(list_tiles(root / "l80")[0])
    # cell (0,1): neighbours (0,0) masked, (0,1),(0,2),(1,0),(1,1),(1,2) valid -> mean of 5
    expect = dequant(q80[[0, 0, 1, 1, 1], [1, 2, 0, 1, 2]]).mean(axis=0)
    np.testing.assert_allclose(x[1], expect, atol=1e-6)


def test_missing_level_uses_fetcher(layers):
    root, q40, _ = layers
    (root / "l40" / "10N" / "t.json").unlink()
    with pytest.raises(FileNotFoundError, match="l40"):
        FeatureBuilder(root, ["l40sd"]).tile(list_tiles(root / "l80")[0])
    fb = FeatureBuilder(root, ["l40sd"], fetch=lambda meta, level: q40 if level == 40 else None)
    x, _ = fb.tile(list_tiles(root / "l80")[0])
    assert x.shape == (64, 64)


def test_unknown_block():
    with pytest.raises(ValueError, match="unknown feature blocks"):
        FeatureBuilder(Path("."), ["l10"])
