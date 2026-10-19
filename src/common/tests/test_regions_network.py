"""Real tile selection over the contiguous US. Skipped by default; run with `make test-network`.
Downloads both tile indexes (~78 MB + ~70 MB) and Natural Earth countries (~200 kB) into data/cache/."""

import pytest

from earthgrep.config import Settings
from earthgrep.regions import conus_land, tiles_in_shape

pytestmark = pytest.mark.network


def test_conus_land_selects_1532_tiles_2024_from_both_mirrors():
    cache = Settings(_env_file=None).cache_dir
    land = conus_land(cache)
    sc = tiles_in_shape(cache, 2024, land, source="sourcecoop")
    gs = tiles_in_shape(cache, 2024, land, source="gcs")
    assert len(sc) == len(gs) == 1532  # experiments/first-tests/pca_spectrum.py, 14 Oct 2026
    assert [(t.zone, t.tile_id) for t in sc] == [(t.zone, t.tile_id) for t in gs]
