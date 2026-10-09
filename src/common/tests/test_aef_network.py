"""Real reads from the Source Cooperative mirror. Skipped by default; run with `make test-network`.
First run downloads the 78 MB tile index into data/cache/."""

import numpy as np
import pytest

from earthgrep.aef import find_tile, load_index, read_level
from earthgrep.config import Settings

pytestmark = pytest.mark.network

TOPAZ = (35.38, -120.06)  # Topaz Solar Farm, CA (test 1 seed)


@pytest.fixture(scope="module")
def tile_url() -> str:
    idx = load_index(Settings(_env_file=None).cache_dir)
    return find_tile(idx, *TOPAZ, year=2024).url


def test_read_l320_overview(tile_url: str) -> None:
    layer = read_level(tile_url, 320)
    assert layer.data.shape == (64, 256, 256)  # 8192 px tile / 32
    assert layer.data.dtype == np.int8
    emb = layer.unit_vectors()
    valid = ~layer.mask.ravel()
    assert valid.any()
    np.testing.assert_allclose(np.linalg.norm(emb[valid], axis=1), 1, atol=1e-3)
