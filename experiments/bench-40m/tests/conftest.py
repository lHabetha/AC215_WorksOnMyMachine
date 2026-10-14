from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine

from earthgrep.aef import DIM, MASKED, quantise, read_level
from earthgrep.layers import TileMeta, write_tile
from earthgrep.testing import unit


@pytest.fixture
def cog_and_layer(tmp_path: Path) -> tuple[Path, Path, TileMeta]:
    """A 16x16 px, 10 m, south-up GeoTIFF with internal overviews (factors 2, 4) in EPSG:32611, plus a one-tile l40
    layer ingested from its 1/4 overview the way earthgrep_ingest does (rows unchanged, channel-last)."""
    rng = np.random.default_rng(1)
    data = quantise(unit(rng.normal(size=(16 * 16, DIM)))).T.reshape(DIM, 16, 16)
    data[:, :4, :4] = MASKED  # the whole first 40 m cell (4 x 4 px), whichever pixel the overview samples
    tf = Affine(10.0, 0.0, 400_160.0, 0.0, 10.0, 3_920_000.0)  # positive y pixel size: row 0 is the southern edge
    cog = tmp_path / "tile.tif"
    profile = dict(
        driver="GTiff",
        width=16,
        height=16,
        count=DIM,
        dtype="int8",
        crs="EPSG:32611",
        transform=tf,
        nodata=MASKED,
        tiled=True,
        blockxsize=16,
        blockysize=16,
    )
    with rasterio.open(cog, "w", **profile) as dst:
        dst.write(data)
        dst.build_overviews([2, 4], Resampling.nearest)
    raw = read_level(str(cog), 40)  # exactly how earthgrep_ingest reads a level
    ov, ov_tf = raw.data, tuple(raw.transform)[:6]
    layer_dir = tmp_path / "l40"
    meta = TileMeta("tile", 2024, 40, 32611, "11N", ov_tf, 4, 4, int((ov[0] != MASKED).sum()), str(cog))
    write_tile(layer_dir, meta, np.moveaxis(ov, 0, -1))
    return cog, layer_dir, meta
