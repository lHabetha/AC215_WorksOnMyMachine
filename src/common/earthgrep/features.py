"""Multi-scale features per cell of a base layer, computed tile by tile (docs/decisions.md D17).

Blocks (64 numbers each, de-quantised AEF values):
- "l80":   the cell itself (the base level; any level works, named here for the default).
- "l320":  the cell of the coarse layer (l320) that contains it: what the surroundings look like (farmland region,
           desert, suburb).
- "n3":    mean of the 3x3 neighbourhood on the base grid (masked neighbours skipped).
- "l40sd": per-dimension standard deviation of the cell's four children one level finer: texture inside the cell.
Training (probes) and scoring (eval, search) both call FeatureBuilder.tile, so a probe always sees the same features.

All layers of one AEF tile share its origin and orientation (south-up, see earthgrep.layers), so parent and children
are found by integer division / multiplication of row and column: the factor between levels is exact.
"""

from collections.abc import Callable
from pathlib import Path

import numpy as np
from scipy import ndimage

from earthgrep.aef import DIM, MASKED
from earthgrep.layers import TileMeta, list_tiles, open_vectors

BLOCKS = ("l80", "l320", "n3", "l40sd")
SCALE = 1 / 127.5**2

# Fetches a tile's int8 (H, W, 64) array at a level when it is not on disk (e.g. streamed l40); None = not available.
Fetcher = Callable[[TileMeta, int], np.ndarray | None]


def dequant(v: np.ndarray) -> np.ndarray:
    f = v.astype(np.float32)
    f *= np.abs(f)
    f *= SCALE
    return f


def stream_level(meta: TileMeta, level: int) -> np.ndarray:
    """Fetcher that reads a tile's level from its source COG overview (Source Cooperative HTTPS), nothing stored.
    About 5 s and 256 MB of transfer per tile at l40."""
    from earthgrep.aef import read_level

    return np.moveaxis(read_level(meta.source_url, level).data, 0, -1)


class FeatureBuilder:
    def __init__(
        self,
        layers_dir: Path,
        blocks: list[str],
        base_m: int = 80,
        coarse_m: int = 320,
        fine_m: int = 40,
        fetch: Fetcher | None = None,
    ) -> None:
        """layers_dir = data/layers/{year}. fetch supplies a level's array for tiles missing on disk."""
        if unknown := set(blocks) - set(BLOCKS):
            raise ValueError(f"unknown feature blocks {unknown}; choose from {BLOCKS}")
        self.blocks, self.base_m, self.coarse_m, self.fine_m = list(blocks), base_m, coarse_m, fine_m
        self.layers_dir, self.fetch = Path(layers_dir), fetch
        self._metas = {
            lv: {m.tile_id: m for m in list_tiles(self.layers_dir / f"l{lv}")}
            for lv in {base_m, coarse_m, fine_m}
            if (self.layers_dir / f"l{lv}").exists()
        }

    @property
    def dim(self) -> int:
        return DIM * len(self.blocks)

    def _level(self, meta: TileMeta, level: int) -> np.ndarray | None:
        """int8 (H, W, 64) of the same AEF tile at another level, from disk or the fetcher."""
        m = self._metas.get(level, {}).get(meta.tile_id)
        if m is not None:
            return open_vectors(self.layers_dir / f"l{level}", m).reshape(m.height, m.width, DIM)
        return self.fetch(meta, level) if self.fetch else None

    def tile(self, meta: TileMeta) -> tuple[np.ndarray, np.ndarray]:
        """(features (H*W, dim) float32, valid (H*W,) bool) for every cell of a base-level tile."""
        h, w = meta.height, meta.width
        base_raw = open_vectors(self.layers_dir / f"l{self.base_m}", meta).reshape(h, w, DIM)
        valid = base_raw[..., 0] != MASKED
        base = dequant(base_raw)
        base[~valid] = 0
        out = []
        for block in self.blocks:
            if block == "l80":
                out.append(base)
            elif block == "n3":
                count = ndimage.uniform_filter(valid.astype(np.float32), size=3, mode="constant")
                mean = ndimage.uniform_filter(base, size=(3, 3, 1), mode="constant")
                out.append(mean / np.maximum(count, 1e-6)[..., None])
            elif block == "l320":
                out.append(self._parent(meta))
            elif block == "l40sd":
                out.append(self._children_sd(meta))
        feats = np.concatenate(out, axis=-1).reshape(h * w, -1)
        return feats.astype(np.float32, copy=False), valid.ravel()

    def _parent(self, meta: TileMeta) -> np.ndarray:
        f, rem = divmod(self.coarse_m, self.base_m)
        coarse = self._level(meta, self.coarse_m)
        if rem or coarse is None:
            raise FileNotFoundError(f"no l{self.coarse_m} for tile {meta.tile_id}")
        c = dequant(coarse)
        c[coarse[..., 0] == MASKED] = 0
        return np.repeat(np.repeat(c, f, axis=0), f, axis=1)[: meta.height, : meta.width]

    def _children_sd(self, meta: TileMeta) -> np.ndarray:
        f, rem = divmod(self.base_m, self.fine_m)
        fine = self._level(meta, self.fine_m)
        if rem or fine is None:
            raise FileNotFoundError(f"no l{self.fine_m} for tile {meta.tile_id}")
        h, w = meta.height, meta.width
        kids = dequant(fine[: h * f, : w * f]).reshape(h, f, w, f, DIM)
        ok = (fine[: h * f, : w * f, 0] != MASKED).reshape(h, f, w, f)[..., None]
        n = ok.sum(axis=(1, 3))
        mean = (kids * ok).sum(axis=(1, 3)) / np.maximum(n, 1)
        var = (((kids - mean[:, None, :, None]) ** 2) * ok).sum(axis=(1, 3)) / np.maximum(n, 1)
        sd = np.sqrt(var).astype(np.float32)
        sd[(n < 2)[..., 0]] = 0
        return sd
