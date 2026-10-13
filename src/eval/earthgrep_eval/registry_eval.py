"""Search quality against a registry (feasibility test 8; MS1 success criteria): precision@k, recall and counts of a
concept search per state, scored at the level of objects (what a user sees), against the registry's footprints.

Protocol (solar_farm vs USPVDB, docs/decisions.md D11):
- Query: a score per cell (here the normalised mean of seed vectors; later a probe).
- Every cell of the tiles touching the state is scored exactly; cells outside the state outline are dropped.
- Objects are grown greedily from the score grid with earthgrep.objects (same rules as tests 5-6) down to a global
  score threshold, then ranked by peak score. Known limitation: an object cut by a tile edge counts as two.
- Truth: registry facilities in the state operating before the layer year, footprints buffered by one cell.
  Facilities that started in the layer year or later are "don't care" (possibly half-built in that year's image),
  and so are the seed facilities themselves. An object touching only don't-care footprints is dropped from the ranking.
- An object is a true positive if any of its cells falls in a true footprint. Recall@K = share of true facilities
  touched by the top-K objects.
"""

from dataclasses import dataclass, field

import geopandas as gpd
import numpy as np
from pyproj import Transformer
from rasterio.features import rasterize
from shapely.geometry import Point, box
from shapely.geometry.base import BaseGeometry

from earthgrep.links import esri_chip_url, gmaps_link
from earthgrep.objects import iter_objects
from earthgrep.runlog import get_logger
from earthgrep_index.exact import ExactIndex
from earthgrep_index.layerview import LayerView, dequantise_rows

log = get_logger("eval")
SIZE_CLASSES_HA = [(0, 5), (5, 20), (20, 100), (100, float("inf"))]
COUNT_THRESHOLDS = [0.85, 0.875, 0.9, 0.925]
CELLS_PER_OBJECT = 30  # sizing the candidate band: global threshold = score of the (K_max * this)-th best cell


@dataclass
class Obj:
    tile_no: int
    r: int
    c: int
    score: float
    area_ha: float
    true_ids: set[int] = field(default_factory=set)
    dont_care: bool = False

    @property
    def tp(self) -> bool:
        return bool(self.true_ids)


def prototype(layer: LayerView, seeds: list[tuple[str, float, float]]) -> tuple[np.ndarray, list[str]]:
    """Normalised mean of the seed cells' vectors (the test-4 query)."""
    vecs, used = [], []
    for name, lat, lon in seeds:
        v = dequantise_rows(layer.gather(np.array([layer.locate(lat, lon)])))[0]
        if np.linalg.norm(v) > 1.5:
            continue  # masked cell
        vecs.append(v / np.linalg.norm(v))
        used.append(name)
    q = np.mean(vecs, axis=0)
    return (q / np.linalg.norm(q)).astype(np.float32), used


def _burn(pairs: list[tuple[BaseGeometry, int]], shape: tuple[int, int], transform: object, dtype: str) -> np.ndarray:
    """Rasterize (geometry, value) pairs onto a tile grid; an empty list gives zeros (rasterio rejects it)."""
    if not pairs:
        return np.zeros(shape, dtype)
    return rasterize(pairs, out_shape=shape, transform=transform, fill=0, dtype=dtype)


def _tiles_for(layer: LayerView, geom: BaseGeometry) -> list[int]:
    return [i for i, t in enumerate(layer.tiles) if geom.intersects(box(*t.wgs84_bounds()))]


def evaluate_state(
    layer: LayerView,
    q: np.ndarray,
    state: str,
    state_geom: BaseGeometry,
    registry: gpd.GeoDataFrame,
    year: int,
    seed_points: list[tuple[float, float]],
    k_max: int | None = None,
) -> dict:
    exact = ExactIndex(layer)
    reg = registry[registry.state == state].reset_index(drop=True)
    seeds = gpd.GeoSeries([Point(lon, lat) for lat, lon in seed_points], crs=4326)
    is_seed = reg.geometry.apply(lambda g: bool(seeds.intersects(g).any())) if len(seeds) else False
    dont_care = (reg.year >= year) | is_seed
    true = reg[~dont_care]
    n_true = len(true)
    k_max = k_max or max(1000, 3 * n_true)

    tiles = _tiles_for(layer, state_geom)
    grids: dict[int, np.ndarray] = {}
    true_r: dict[int, np.ndarray] = {}
    dc_r: dict[int, np.ndarray] = {}
    projected: dict[int, tuple[gpd.GeoSeries, gpd.GeoSeries, gpd.GeoSeries]] = {}  # per EPSG
    for t in tiles:
        meta = layer.tiles[t]
        if meta.epsg not in projected:
            projected[meta.epsg] = (
                gpd.GeoSeries([state_geom], crs=4326).to_crs(meta.epsg),
                true.geometry.to_crs(meta.epsg).buffer(meta.level_m),
                reg[dont_care].geometry.to_crs(meta.epsg).buffer(meta.level_m),
            )
        st, tg, dg = projected[meta.epsg]
        shape, tf = (meta.height, meta.width), meta.affine
        inside = _burn([(g, 1) for g in st], shape, tf, "uint8").astype(bool)
        if not inside.any():
            continue
        s = exact.tile_scores(t, q).reshape(shape)
        s[~inside] = -np.inf
        grids[t] = s
        true_r[t] = _burn([(g, int(i) + 1) for g, i in zip(tg, true.index, strict=True)], shape, tf, "int32")
        dc_r[t] = _burn([(g, 1) for g in dg], shape, tf, "uint8")
    log.info("scored", extra={"state": state, "tiles": len(grids), "true": n_true, "dont_care": int(dont_care.sum())})

    # Global candidate band: objects are grown down to the score of the (k_max * CELLS_PER_OBJECT)-th best cell.
    m = k_max * CELLS_PER_OBJECT
    pool = np.concatenate([np.partition(g.ravel(), -min(m, g.size))[-min(m, g.size) :] for g in grids.values()])
    pool = pool[np.isfinite(pool)]
    t_band = float(np.partition(pool, -min(m, pool.size))[-min(m, pool.size)])

    objs: list[Obj] = []
    level = layer.level_m
    for t, g in grids.items():
        for o in iter_objects(g.copy(), n=10**9, cell_m=level):
            if o["max"] < t_band:
                break
            rows, cols = o["rows"], o["cols"]
            hit = set(true_r[t][rows, cols].tolist()) - {0}
            objs.append(
                Obj(t, o["r"], o["c"], o["max"], o["area_ha"], {i - 1 for i in hit},
                    dont_care=not hit and bool(dc_r[t][rows, cols].any()))
            )  # fmt: skip
    ranked = sorted((o for o in objs if not o.dont_care), key=lambda o: -o.score)
    log.info("objects", extra={"state": state, "objects": len(ranked), "band": round(t_band, 4)})

    def recall_at(k: int, subset: np.ndarray | None = None) -> float:
        found = set().union(*(o.true_ids for o in ranked[:k])) if ranked else set()
        pool_ids = set(true.index if subset is None else true.index[subset])
        return round(len(found & pool_ids) / max(1, len(pool_ids)), 4)

    def cap_recall_at(k: int) -> float:
        found = set().union(*(o.true_ids for o in ranked[:k])) if ranked else set()
        cap = true.cap_ac_mw.fillna(0)
        return round(float(cap[list(found & set(true.index))].sum() / max(1e-9, cap.sum())), 4)

    k_main = min(100, n_true)
    ks_p = sorted({10, 30, 100, k_main})
    ks_r = sorted({100, n_true, 3 * n_true, k_max})
    lat_lon = _peaks_latlon(layer, ranked[:200])
    return {
        "state": state,
        "tiles": len(grids),
        "n_true": n_true,
        "n_dont_care": int(dont_care.sum()),
        "band_threshold": round(t_band, 4),
        "objects_in_band": len(ranked),
        "precision": {k: round(float(np.mean([o.tp for o in ranked[:k]])), 4) if ranked[:k] else None for k in ks_p},
        "precision_main_k": k_main,
        "recall": {k: recall_at(k) for k in ks_r},
        "recall_by_size_at_3n": {
            f"{lo:g}-{hi:g} ha": {
                "n": int(((true.area_ha >= lo) & (true.area_ha < hi)).sum()),
                "recall": recall_at(3 * n_true, ((true.area_ha >= lo) & (true.area_ha < hi)).to_numpy()),
            }
            for lo, hi in SIZE_CLASSES_HA
        },
        "capacity_recall_at_3n": cap_recall_at(3 * n_true),
        "counts": {f"{t:g}": sum(o.score >= t for o in ranked) for t in COUNT_THRESHOLDS},
        "top": [
            {
                "rank": i + 1,
                "score": round(o.score, 4),
                "tp": o.tp,
                "area_ha": round(o.area_ha, 1),
                "lat": la,
                "lon": lo,
                "facility": [str(true.loc[j, "name"]) for j in sorted(o.true_ids)][:2],
            }
            for i, (o, (la, lo)) in enumerate(zip(ranked[:200], lat_lon, strict=True))
        ],
    }


def _peaks_latlon(layer: LayerView, objs: list[Obj]) -> list[tuple[float, float]]:
    out = []
    for o in objs:
        meta = layer.tiles[o.tile_no]
        x, y = meta.cell_xy(np.array([o.r * meta.width + o.c]))
        lon, lat = Transformer.from_crs(meta.epsg, 4326, always_xy=True).transform(x[0], y[0])
        out.append((round(float(lat), 5), round(float(lon), 5)))
    return out


def report_md(results: list[dict], seeds_used: list[str], year: int, level_m: int) -> str:
    lines = [
        f"# Solar search vs USPVDB: mean of {len(seeds_used)} seeds, {year}, l{level_m}",
        "",
        f"Seeds (test 4): {', '.join(seeds_used)}. Objects as in tests 5-6; truth = USPVDB facilities operating before "
        f"{year}, footprints buffered by one cell; facilities from {year} on and the seed facilities are don't-care.",
        "",
        "| state | true sites | P@10 | P@30 | P@100 | P@k (k) | R@100 | R@n | R@3n | capacity R@3n | objects ≥ 0.9 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        p, rc, n = r["precision"], r["recall"], r["n_true"]
        lines.append(
            f"| {r['state']} | {n} | {p.get(10)} | {p.get(30)} | {p.get(100)} | {p.get(r['precision_main_k'])} "
            f"({r['precision_main_k']}) | {rc.get(100)} | {rc.get(n)} | {rc.get(3 * n)} | {r['capacity_recall_at_3n']} "
            f"| {r['counts'].get('0.9')} |"
        )
    lines += ["", "Recall at 3n by site size (n sites, recall):", "",
              "| state | " + " | ".join(results[0]["recall_by_size_at_3n"]) + " |",
              "|---|" + "---|" * len(results[0]["recall_by_size_at_3n"])]  # fmt: skip
    for r in results:
        cells = [f"{v['n']}: {v['recall']}" for v in r["recall_by_size_at_3n"].values()]
        lines.append(f"| {r['state']} | " + " | ".join(cells) + " |")
    for r in results:
        fps = [h for h in r["top"] if not h["tp"]][:15]
        lines += ["", f"## {r['state']}: first 15 false positives (check by eye)", "",
                  "| rank | score | ha | lat, lon | map | chip |", "|---|---|---|---|---|---|"]  # fmt: skip
        lines += [
            f"| {h['rank']} | {h['score']} | {h['area_ha']} | {h['lat']}, {h['lon']} "
            f"| [maps]({gmaps_link(h['lat'], h['lon'])}) | [chip]({esri_chip_url(h['lat'], h['lon'], half_km=0.6)}) |"
            for h in fps
        ]
    lines += [
        "",
        "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. "
        "Solar facility data: U.S. Large-Scale Solar Photovoltaic Database (USGS and LBNL), https://energy.usgs.gov/uspvdb.",
    ]
    return "\n".join(lines) + "\n"
