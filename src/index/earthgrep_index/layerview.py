"""A layer on disk as one searchable collection of vectors.

Internal ids address a cell inside the layer: (tile number << 32) | row-major offset in the tile. Tile numbers
follow the sorted order of earthgrep.layers.list_tiles, so they are stable for an unchanged layer; ANN manifests
record the tile list and refuse to load against a different one. The API never sees internal ids: results are
converted to packed cell ids (earthgrep.grid) and WGS84 centres.
"""

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from pyproj import Transformer

from earthgrep.aef import DIM
from earthgrep.layers import TileMeta, list_tiles, masked_rows, open_vectors

_OFFSET_BITS = 32
_OFFSET_MASK = (1 << _OFFSET_BITS) - 1
SCALE = 1 / 127.5**2  # dequantise(v) == v * |v| * SCALE (dataset README formula, rearranged)


def internal_ids(tile_no: int, offsets: np.ndarray) -> np.ndarray:
    return (np.int64(tile_no) << _OFFSET_BITS) | offsets.astype(np.int64)


def tile_id_range(tile_no: int) -> tuple[int, int]:
    """[first, end) of the internal ids of one tile."""
    return int(tile_no) << _OFFSET_BITS, (int(tile_no) + 1) << _OFFSET_BITS


def split_ids(ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return ids >> _OFFSET_BITS, ids & _OFFSET_MASK


def dequantise_rows(v: np.ndarray) -> np.ndarray:
    """int8 rows -> float32 via v * |v| / 127.5**2 (same values as earthgrep.aef.dequantise, fewer passes)."""
    f = v.astype(np.float32)
    f *= np.abs(f)
    f *= SCALE
    return f


@dataclass
class Hits:
    ids: np.ndarray  # internal ids, int64, best first
    scores: np.ndarray  # float32, descending


def top_k(ids: np.ndarray, scores: np.ndarray, k: int) -> Hits:
    if len(scores) > k:
        part = np.argpartition(-scores, k - 1)[:k]
        ids, scores = ids[part], scores[part]
    order = np.argsort(-scores, kind="stable")
    return Hits(ids[order], scores[order])


class LayerView:
    def __init__(self, layer_dir: Path, tile_ids: Collection[str] | None = None) -> None:
        """tile_ids restricts the view to a subset of the layer's tiles (e.g. a region)."""
        self.layer_dir = Path(layer_dir)
        self.tiles: list[TileMeta] = list_tiles(self.layer_dir)
        if tile_ids is not None:
            wanted = set(tile_ids)
            self.tiles = [t for t in self.tiles if t.tile_id in wanted]
        if not self.tiles:
            raise FileNotFoundError(f"no tiles in {self.layer_dir}" + (" for the requested subset" if tile_ids else ""))
        levels = {t.level_m for t in self.tiles}
        if len(levels) != 1:
            raise ValueError(f"mixed levels in {self.layer_dir}: {levels}")
        self.level_m = levels.pop()
        self._vectors = [open_vectors(self.layer_dir, t) for t in self.tiles]

    @property
    def tile_ids(self) -> list[str]:
        return [t.tile_id for t in self.tiles]

    @property
    def n_valid(self) -> int:
        return sum(t.valid_cells for t in self.tiles)

    def vectors(self, tile_no: int) -> np.ndarray:
        return self._vectors[tile_no]

    def valid_offsets(self, tile_no: int) -> np.ndarray:
        return np.flatnonzero(~masked_rows(self._vectors[tile_no]))

    def gather(self, ids: np.ndarray) -> np.ndarray:
        """int8 (len(ids), 64) rows for internal ids, in the given order."""
        out = np.empty((len(ids), DIM), np.int8)
        tiles, offs = split_ids(ids)
        for t in np.unique(tiles):
            sel = tiles == t
            out[sel] = self._vectors[int(t)][offs[sel]]
        return out

    def cell_ids(self, ids: np.ndarray) -> np.ndarray:
        tiles, offs = split_ids(ids)
        out = np.empty(len(ids), np.int64)
        for t in np.unique(tiles):
            sel = tiles == t
            out[sel] = self.tiles[int(t)].cell_ids()[offs[sel]]
        return out

    def latlon(self, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        tiles, offs = split_ids(ids)
        lat, lon = np.empty(len(ids)), np.empty(len(ids))
        for t in np.unique(tiles):
            sel = tiles == t
            meta = self.tiles[int(t)]
            x, y = meta.cell_xy(offs[sel])
            lon[sel], lat[sel] = Transformer.from_crs(meta.epsg, 4326, always_xy=True).transform(x, y)
        return lat, lon

    def locate(self, lat: float, lon: float) -> int:
        """Internal id of the cell containing a WGS84 point."""
        for no, meta in enumerate(self.tiles):
            x, y = Transformer.from_crs(4326, meta.epsg, always_xy=True).transform(lon, lat)
            col, row = ~meta.affine @ (x, y)
            c, r = int(np.floor(col)), int(np.floor(row))
            if 0 <= r < meta.height and 0 <= c < meta.width and meta.zone[:-1] == str(utm_zone(lon)):
                return int(internal_ids(no, np.array([r * meta.width + c]))[0])
        raise ValueError(f"({lat}, {lon}) is not in this layer")

    def exact_scores(self, q: np.ndarray, ids: np.ndarray) -> np.ndarray:
        return dequantise_rows(self.gather(ids)) @ q


def utm_zone(lon: float) -> int:
    return int((lon + 180) // 6) + 1
