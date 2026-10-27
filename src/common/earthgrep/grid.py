"""Cell identity: (UTM zone, level, row, col) packed into one 64-bit integer (docs/decisions.md D6).

- Cells live on a zone-wide grid at each level, anchored at easting E0 = 160 m and northing 0:
  col = floor((easting - 160) / level_m), row = floor(northing / level_m), in the zone's UTM CRS
  (EPSG 326zz north, 327zz south).
- Why 160 m: measured on the AEF tile index (all 1,924 tiles touching the CONUS bounding box, every year 2017-2025),
  tile origins satisfy (west - 160) % 640 == 0 and north % 640 == 0, tiles are 81,920 m squares on an 81,920 m
  step, and no tile reaches outside its zone's 6-degree band. So with this anchor every overview level from l10 to
  l640 aligns exactly with our grid, cells nest across levels (parent = row // 2, col // 2), and no cell appears in
  two tiles or two zones. [verify] outside CONUS before ingesting other regions.
- Bit layout (59 of 64 bits used, top bit 0 so ids stay positive in int64):
  hemisphere 1 | zone 6 | level index 4 | row 24 | col 24.
  Row and col are < 2**24 even at 10 m (northing < 1e7 m, easting < 1e6 m).
"""

import math
from dataclasses import dataclass

import numpy as np

from earthgrep.levels import overview_index

E0 = 160.0  # easting of the grid anchor, metres
_COL_BITS = 24
_ROW_BITS = 24
_LEVEL_BITS = 4
_ZONE_BITS = 6
_MAX_RC = 1 << _COL_BITS


@dataclass(frozen=True)
class Cell:
    zone: int  # 1..60
    south: bool
    level_m: int
    row: int
    col: int

    @property
    def epsg(self) -> int:
        return (32700 if self.south else 32600) + self.zone

    def parent(self) -> Cell:
        return Cell(self.zone, self.south, self.level_m * 2, self.row // 2, self.col // 2)

    def children(self) -> list[Cell]:
        lv = self.level_m // 2
        overview_index(lv)
        return [Cell(self.zone, self.south, lv, 2 * self.row + dr, 2 * self.col + dc) for dr in (0, 1) for dc in (0, 1)]

    def centre_xy(self) -> tuple[float, float]:
        """Cell centre in the zone's UTM CRS (metres)."""
        return (E0 + (self.col + 0.5) * self.level_m, (self.row + 0.5) * self.level_m)


def zone_from_epsg(epsg: int) -> tuple[int, bool]:
    if 32601 <= epsg <= 32660:
        return epsg - 32600, False
    if 32701 <= epsg <= 32760:
        return epsg - 32700, True
    raise ValueError(f"not a WGS84 UTM EPSG code: {epsg}")


def cell_at(epsg: int, level_m: int, x: float, y: float) -> Cell:
    """Cell containing UTM point (x, y)."""
    zone, south = zone_from_epsg(epsg)
    overview_index(level_m)
    return Cell(zone, south, level_m, math.floor(y / level_m), math.floor((x - E0) / level_m))


def _header(zone: int, south: bool, level_m: int) -> int:
    return (((int(south) << _ZONE_BITS) | zone) << _LEVEL_BITS) | overview_index(level_m)


def pack(cell: Cell) -> int:
    if not (0 <= cell.row < _MAX_RC and 0 <= cell.col < _MAX_RC):
        raise ValueError(f"row/col out of range: {cell}")
    return (((_header(cell.zone, cell.south, cell.level_m) << _ROW_BITS) | cell.row) << _COL_BITS) | cell.col


def unpack(cell_id: int) -> Cell:
    col = cell_id & (_MAX_RC - 1)
    cell_id >>= _COL_BITS
    row = cell_id & ((1 << _ROW_BITS) - 1)
    cell_id >>= _ROW_BITS
    level_m = 10 * 2 ** (cell_id & ((1 << _LEVEL_BITS) - 1))
    cell_id >>= _LEVEL_BITS
    zone = cell_id & ((1 << _ZONE_BITS) - 1)
    south = bool(cell_id >> _ZONE_BITS)
    return Cell(zone, south, level_m, row, col)


def in_hemisphere(epsg: int, ys: np.ndarray) -> np.ndarray:
    """True where a UTM northing lies on its CRS's side of the equator (north: y >= 0, south: y < 10,000,000).
    AEF tiles near the equator exist in both hemispheres' CRSs; a cell beyond the equator belongs to the other
    hemisphere's tile, like D14's zone band (measured 26 Oct 2026: 53 of 9,353 tiles of the americas-europe set)."""
    _, south = zone_from_epsg(epsg)
    return ys < 10_000_000 if south else ys >= 0


def tile_cell_ids(
    epsg: int, level_m: int, transform: tuple[float, ...], height: int, width: int, strict: bool = True
) -> np.ndarray:
    """Packed cell ids (int64, row-major over the stored array, length height*width) for a tile with the given
    affine transform (rasterio order a, b, c, d, e, f). Either orientation works: AEF tiles are stored south-up
    (e > 0, origin at the south-west corner; measured on all sampled CONUS tiles 2017-2025, 12 Oct 2026).
    Requires the tile to be aligned with the grid at this level (true for AEF tiles, see above). strict=False allows
    cells beyond the equator (ids of those cells are placeholders; drop them with in_hemisphere)."""
    zone, south = zone_from_epsg(epsg)
    a, b, c, d, e, f = transform[:6]
    if b or d or abs(a) != level_m or abs(e) != level_m:
        raise ValueError(f"expected an unrotated l{level_m} transform, got {transform[:6]}")
    if (c - E0) % level_m or f % level_m:
        raise ValueError(f"tile origin ({c}, {f}) is not aligned with the l{level_m} grid")
    xs = c + (np.arange(width) + 0.5) * a
    ys = f + (np.arange(height) + 0.5) * e
    cols = np.floor((xs - E0) / level_m).astype(np.int64)
    rows = np.floor(ys / level_m).astype(np.int64)
    if rows.min() < 0 or rows.max() >= _MAX_RC or cols.min() < 0 or cols.max() >= _MAX_RC:
        if strict:
            raise ValueError("tile outside the packable row/col range")
        # strict=False: the caller drops these cells (in_hemisphere); give them a harmless placeholder id
        rows, cols = np.clip(rows, 0, _MAX_RC - 1), np.clip(cols, 0, _MAX_RC - 1)
    head = np.int64(_header(zone, south, level_m) << (_ROW_BITS + _COL_BITS))
    return (head | (rows[:, None] << _COL_BITS) | cols[None, :]).ravel()
