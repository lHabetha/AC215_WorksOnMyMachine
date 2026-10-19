"""On-disk layer format (docs/decisions.md D4, provisional): one int8 array per AEF tile and level.

    {data_dir}/layers/{year}/l{level}/{zone}/{tile_id}.npy    int8, shape (H, W, 64), row-major, -128 = masked
    {data_dir}/layers/{year}/l{level}/{zone}/{tile_id}.json   TileMeta

Channel-last so each cell's 64 values are contiguous: a tile memory-maps directly to an (H*W, 64) matrix.
Rows are stored as in the source COG, which for AEF is south-up (row 0 = southern edge). Never assume an
orientation: TileMeta.transform is the array's affine transform and every coordinate is derived from it.
Values are the source quantisation, unchanged (earthgrep.aef.dequantise to get floats).
The .json is written after the .npy, so a tile with a .json is complete (ingest resumes on that).
"""

import json
import os
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from affine import Affine
from pyproj import Transformer

from earthgrep.aef import DIM, MASKED
from earthgrep.grid import tile_cell_ids


@dataclass(frozen=True)
class TileMeta:
    tile_id: str
    year: int
    level_m: int
    epsg: int
    zone: str  # e.g. "11N"
    transform: tuple[float, float, float, float, float, float]  # affine of the stored array, rasterio order a..f
    height: int
    width: int
    valid_cells: int
    source_url: str

    @property
    def n_cells(self) -> int:
        return self.height * self.width

    def cell_ids(self) -> np.ndarray:
        return tile_cell_ids(self.epsg, self.level_m, self.transform, self.height, self.width)

    @property
    def affine(self) -> Affine:
        """Pixel (col, row) -> UTM transform of the stored array."""
        return Affine(*self.transform)

    def wgs84_bounds(self) -> tuple[float, float, float, float]:
        """(west, south, east, north) of the tile in WGS84, from its four corners."""
        w, h = self.width, self.height
        xs, ys = zip(*(self.affine @ (c, r) for c, r in [(0, 0), (w, 0), (w, h), (0, h)]), strict=True)
        lon, lat = Transformer.from_crs(self.epsg, 4326, always_xy=True).transform(list(xs), list(ys))
        return min(lon), min(lat), max(lon), max(lat)

    def cell_xy(self, offsets: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """UTM centre coordinates of cells given by row-major offsets within the tile."""
        r, c = np.divmod(np.asarray(offsets), self.width)
        a, _, x0, _, e, y0 = self.transform
        return x0 + (c + 0.5) * a, y0 + (r + 0.5) * e


def tile_paths(layer_dir: Path, zone: str, tile_id: str) -> tuple[Path, Path]:
    d = Path(layer_dir) / zone
    return d / f"{tile_id}.npy", d / f"{tile_id}.json"


def write_tile(layer_dir: Path, meta: TileMeta, data: np.ndarray) -> None:
    """data: int8 (H, W, 64). Atomic per file; .json last."""
    if data.shape != (meta.height, meta.width, DIM) or data.dtype != np.int8:
        raise ValueError(f"expected int8 {(meta.height, meta.width, DIM)}, got {data.dtype} {data.shape}")
    npy, js = tile_paths(layer_dir, meta.zone, meta.tile_id)
    npy.parent.mkdir(parents=True, exist_ok=True)
    tmp = npy.with_suffix(".npy.tmp")
    with open(tmp, "wb") as f:
        np.save(f, np.ascontiguousarray(data))
    os.replace(tmp, npy)
    tmp = js.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(asdict(meta), indent=1))
    os.replace(tmp, js)


def is_complete(layer_dir: Path, zone: str, tile_id: str) -> bool:
    return tile_paths(layer_dir, zone, tile_id)[1].exists()


def _meta(d: dict) -> TileMeta:
    """JSON stores the transform as a list; TileMeta wants a tuple."""
    fields = dict(d)
    fields["transform"] = tuple(fields["transform"])
    return TileMeta(**fields)


def list_tiles(layer_dir: Path) -> list[TileMeta]:
    """All complete tiles of a layer, sorted by (zone, tile_id) so internal tile numbers are stable."""
    metas = [_meta(json.loads(p.read_text())) for p in Path(layer_dir).glob("*/*.json")]
    return sorted(metas, key=lambda m: (m.zone, m.tile_id))


def open_vectors(layer_dir: Path, meta: TileMeta) -> np.ndarray:
    """Memory-mapped (H*W, 64) int8 view of a tile."""
    arr = np.load(tile_paths(layer_dir, meta.zone, meta.tile_id)[0], mmap_mode="r")
    return arr.reshape(-1, DIM)


def masked_rows(vectors: np.ndarray) -> np.ndarray:
    """Masked cells have -128 in all channels (dataset README). Checking channel 0 is enough: a valid unit vector
    cannot quantise to -128 in any channel (that would need a component of about -1)."""
    return vectors[:, 0] == MASKED


def iter_layer(layer_dir: Path) -> Iterator[tuple[int, TileMeta, np.ndarray]]:
    for i, meta in enumerate(list_tiles(layer_dir)):
        yield i, meta, open_vectors(layer_dir, meta)
