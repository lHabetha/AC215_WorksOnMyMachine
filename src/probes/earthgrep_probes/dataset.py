"""Training samples for a concept probe from registry footprints (solar_farm <- USPVDB), docs/CONTEXT.md 5.5.

Per tile of the training states we rasterise, on the tile's own grid:
- state code (which training state a cell is in; 0 = none),
- positive sites: footprints of facilities operating before the layer year, eroded by half a cell so edge cells
  that mix panels and surroundings are not positives (small sites whose erosion is empty keep their full footprint),
- exclusion: every registry footprint of any year buffered by 500 m; never sampled as a negative.
Positives are capped per site so the largest farms do not dominate. Random negatives are drawn uniformly from
non-excluded valid cells; hard negatives are the cells a first model scores highest outside the exclusion zone.
Known noise: unregistered real panels (< 1 MW, rooftops, missing sites) can be drawn as negatives.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
from rasterio.features import rasterize
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from earthgrep.features import FeatureBuilder
from earthgrep.runlog import get_logger
from earthgrep_index.layerview import LayerView

log = get_logger("probes")
EXCLUDE_M = 500.0
KIND_POS, KIND_RANDOM, KIND_HARD = 1, 0, 2


@dataclass
class Samples:
    x: np.ndarray  # (n, d) float32 features from earthgrep.features (what the probe applies to)
    y: np.ndarray  # (n,) int8
    kind: np.ndarray  # (n,) int8: KIND_POS / KIND_RANDOM / KIND_HARD
    state: np.ndarray  # (n,) int16 index into the state list, for grouped cross-validation
    site: np.ndarray  # (n,) int32 registry row of a positive, -1 otherwise

    @staticmethod
    def concat(parts: list[Samples]) -> Samples:
        return Samples(*(np.concatenate([getattr(p, f) for p in parts]) for f in ("x", "y", "kind", "state", "site")))

    @staticmethod
    def empty(dim: int) -> Samples:
        return Samples(
            np.empty((0, dim), np.float32), *(np.empty(0, d) for d in (np.int8, np.int8, np.int16, np.int32))
        )

    def __len__(self) -> int:
        return len(self.y)


@dataclass
class TileContext:
    tile_no: int
    state: np.ndarray  # (H*W,) int16: 1 + index into states, 0 outside
    site: np.ndarray  # (H*W,) int32: 1 + registry row of a positive footprint, 0 otherwise
    excluded: np.ndarray  # (H*W,) bool


class LabelGrid:
    """Rasterises states and registry footprints onto tiles, projecting each geometry set once per UTM zone."""

    def __init__(
        self, layer: LayerView, states: dict[str, BaseGeometry], registry: gpd.GeoDataFrame, year: int
    ) -> None:
        self.layer, self.state_names = layer, list(states)
        self._states = gpd.GeoSeries(list(states.values()), crs=4326)
        reg = registry[registry.state.isin(self.state_names)].reset_index(drop=True)
        self.registry = reg
        self._positive = reg[reg.year < year]
        self._all = registry  # exclusion uses every footprint, including other states near borders
        self._projected: dict[int, tuple] = {}
        union = self._states.union_all()
        self.tiles = [i for i, t in enumerate(layer.tiles) if union.intersects(box(*t.wgs84_bounds()))]

    def _proj(self, epsg: int, level: int) -> tuple:
        if epsg not in self._projected:
            pos = self._positive.geometry.to_crs(epsg)
            eroded = pos.buffer(-level / 2)
            pos = gpd.GeoSeries([e if not e.is_empty else p for e, p in zip(eroded, pos, strict=True)], crs=epsg)
            self._projected[epsg] = (
                self._states.to_crs(epsg),
                pos,
                self._positive.index.to_numpy(),
                self._all.geometry.to_crs(epsg).buffer(EXCLUDE_M),
            )
        return self._projected[epsg]

    def context(self, tile_no: int) -> TileContext:
        meta = self.layer.tiles[tile_no]
        states, pos, pos_rows, excl = self._proj(meta.epsg, meta.level_m)
        shape, tf = (meta.height, meta.width), meta.affine
        bounds = box(*(tf @ (0, 0)), *(tf @ (meta.width, meta.height)))  # any corner order works for intersects

        def burn(geoms: gpd.GeoSeries, values: np.ndarray, dtype: str) -> np.ndarray:
            hit = np.flatnonzero(geoms.intersects(bounds.envelope).to_numpy())
            if len(hit) == 0:
                return np.zeros(shape, dtype).ravel()
            pairs = [(geoms.iloc[i], int(values[i])) for i in hit]
            return rasterize(pairs, out_shape=shape, transform=tf, fill=0, dtype=dtype).ravel()

        return TileContext(
            tile_no,
            burn(states, np.arange(1, len(states) + 1), "int16"),
            burn(pos, pos_rows + 1, "int32"),
            burn(excl, np.ones(len(excl), int), "uint8").astype(bool),
        )

    def contexts(self) -> Iterator[TileContext]:
        """Tiles with at least one cell in the states. self.tiles is selected by WGS84 bounding box, which is wider
        than the tile: a few touch a state's box but not the state (and may lack layers ingested by footprint)."""
        for t in self.tiles:
            ctx = self.context(t)
            if (ctx.state > 0).any():
                yield ctx


def positives_and_random(
    grid: LabelGrid, fb: FeatureBuilder, per_site: int, random_rate: float, rng: np.random.Generator
) -> tuple[Samples, Samples]:
    """One pass over the tiles: positive cells (capped per site afterwards) and random negatives, as features."""
    pos_x, pos_site, pos_state = [], [], []
    neg_parts: list[Samples] = []
    for n, ctx in enumerate(grid.contexts(), 1):
        feats, valid = fb.tile(grid.layer.tiles[ctx.tile_no])
        p = np.flatnonzero((ctx.site > 0) & valid & (ctx.state > 0))
        if len(p):
            pos_x.append(feats[p])
            pos_site.append(ctx.site[p] - 1)
            pos_state.append(ctx.state[p] - 1)
        k = rng.binomial(len(valid), random_rate)
        cand = np.unique(rng.integers(0, len(valid), size=k))
        cand = cand[valid[cand] & (ctx.state[cand] > 0) & ~ctx.excluded[cand]]
        if len(cand):
            neg_parts.append(_samples(feats[cand], 0, KIND_RANDOM, ctx.state[cand] - 1))
        if n % 200 == 0:
            log.info("sampling", extra={"tiles": n, "of": len(grid.tiles)})
    x, sites, states = np.concatenate(pos_x), np.concatenate(pos_site), np.concatenate(pos_state)
    keep = []
    for site in np.unique(sites):
        idx = np.flatnonzero(sites == site)
        keep.append(idx if len(idx) <= per_site else rng.choice(idx, per_site, replace=False))
    keep = np.sort(np.concatenate(keep))
    pos = _samples(x[keep], 1, KIND_POS, states[keep], sites[keep])
    return pos, Samples.concat(neg_parts) if neg_parts else Samples.empty(fb.dim)


def hard_negatives(
    grid: LabelGrid,
    fb: FeatureBuilder,
    logit: Callable[[np.ndarray], np.ndarray],
    per_tile: int,
    min_logit: float = 0.0,
) -> Samples:
    """The cells a model scores highest (logit > min_logit) outside the exclusion zone, at most per_tile per tile."""
    parts: list[Samples] = []
    for n, ctx in enumerate(grid.contexts(), 1):
        feats, valid = fb.tile(grid.layer.tiles[ctx.tile_no])
        z = np.full(len(valid), -np.inf, np.float32)
        z[valid] = logit(feats[valid])
        cand = np.flatnonzero((ctx.state > 0) & ~ctx.excluded & (z > min_logit))
        if len(cand) > per_tile:
            cand = np.sort(cand[np.argpartition(-z[cand], per_tile - 1)[:per_tile]])
        if len(cand):
            parts.append(_samples(feats[cand], 0, KIND_HARD, ctx.state[cand] - 1))
        if n % 200 == 0:
            log.info("mining", extra={"tiles": n, "of": len(grid.tiles)})
    return Samples.concat(parts) if parts else Samples.empty(fb.dim)


def _samples(x: np.ndarray, y: int, kind: int, state: np.ndarray, site: np.ndarray | None = None) -> Samples:
    n = len(x)
    return Samples(
        np.ascontiguousarray(x, np.float32),
        np.full(n, y, np.int8),
        np.full(n, kind, np.int8),
        np.asarray(state, np.int16),
        np.full(n, -1, np.int32) if site is None else np.asarray(site, np.int32),
    )
