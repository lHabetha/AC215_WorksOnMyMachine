"""Synthetic layers for offline tests (no network, no real data): tiles in the earthgrep.layers format with random
unit vectors around a few cluster centres, some masked cells, and grid-aligned origins in two UTM zones."""

from pathlib import Path

import numpy as np

from earthgrep.aef import DIM, MASKED, quantise
from earthgrep.layers import TileMeta, write_tile

# (zone, epsg, x0, y0, south_up): aligned with the grid at every level up to 640 m (see earthgrep.grid). One tile is
# north-up (origin at its north-west corner) and one south-up (origin at its south-west corner, as AEF stores them),
# so tests exercise both orientations.
TILE_ORIGINS = [("10N", 32610, 600_160.0, 3_920_000.0, False), ("11N", 32611, 400_160.0, 3_920_000.0, True)]


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def make_layer(
    layer_dir: Path, level_m: int = 80, size: int = 48, n_clusters: int = 5, masked_frac: float = 0.1, seed: int = 0
) -> np.ndarray:
    """Write one size x size tile per entry of TILE_ORIGINS. Returns the cluster centres (n_clusters, 64)."""
    rng = np.random.default_rng(seed)
    centres = unit(rng.normal(size=(n_clusters, DIM)))
    for no, (zone, epsg, x0, y0, south_up) in enumerate(TILE_ORIGINS):
        labels = rng.integers(n_clusters, size=size * size)
        vecs = unit(centres[labels] + 0.15 * rng.normal(size=(size * size, DIM)))
        data = quantise(vecs)
        masked = rng.random(size * size) < masked_frac
        data[masked] = MASKED
        meta = TileMeta(
            tile_id=f"synthetic-{no}",
            year=2024,
            level_m=level_m,
            epsg=epsg,
            zone=zone,
            transform=(float(level_m), 0.0, x0, 0.0, level_m if south_up else -float(level_m), y0),
            height=size,
            width=size,
            valid_cells=int((~masked).sum()),
            source_url="synthetic",
        )
        write_tile(layer_dir, meta, data.reshape(size, size, DIM))
    return centres
