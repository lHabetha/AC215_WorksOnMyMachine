"""Cell identity: (UTM zone, level, row, col) packed into one 64-bit integer.

PROVISIONAL [open] (docs/decisions.md D6, docs/CONTEXT.md 5.2). Assumptions made explicit here:
- Cells live on a zone-wide grid at each level: col = floor(easting / level_m), row = floor(northing / level_m),
  using the cell's centre in the zone's native UTM CRS (EPSG 326zz north, 327zz south). Because every level is
  10 m times a power of two, cells nest exactly: a cell's parent is (row // 2, col // 2) one level up.
- [verify] whether AEF tile origins are multiples of the coarsest level we store. If they are not, overview cells
  straddle grid cells and ingest must assign each overview cell by its centre (which is what cell_id_at does).
- Bit layout (59 of 64 bits used, top bit 0 so ids stay positive in int64):
  hemisphere 1 | zone 6 | level index 4 | row 24 | col 24.
  Row and col are < 2**24 even at 10 m (northing < 1e7 m, easting < 1e6 m).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from earthgrep.levels import overview_index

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
        return ((self.col + 0.5) * self.level_m, (self.row + 0.5) * self.level_m)


def zone_from_epsg(epsg: int) -> tuple[int, bool]:
    if 32601 <= epsg <= 32660:
        return epsg - 32600, False
    if 32701 <= epsg <= 32760:
        return epsg - 32700, True
    raise ValueError(f"not a WGS84 UTM EPSG code: {epsg}")


def cell_at(epsg: int, level_m: int, x: float, y: float) -> Cell:
    """Cell containing UTM point (x, y). Pass the cell centre when assigning source pixels."""
    zone, south = zone_from_epsg(epsg)
    overview_index(level_m)
    return Cell(zone, south, level_m, math.floor(y / level_m), math.floor(x / level_m))


def pack(cell: Cell) -> int:
    if not (0 <= cell.row < _MAX_RC and 0 <= cell.col < _MAX_RC):
        raise ValueError(f"row/col out of range: {cell}")
    v = int(cell.south)
    v = (v << _ZONE_BITS) | cell.zone
    v = (v << _LEVEL_BITS) | overview_index(cell.level_m)
    v = (v << _ROW_BITS) | cell.row
    return (v << _COL_BITS) | cell.col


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
