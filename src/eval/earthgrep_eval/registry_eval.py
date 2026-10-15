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
- Strict variant (test 11): an object is a true positive only if its peak cell falls in a true footprint, and it
  finds only that one site. Objects can reach the 10 km search box (up to ~40,000 ha), and a field region that size
  touches some solar site by chance in a solar-dense state; the strict numbers cannot be inflated that way.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from rasterio.features import rasterize
from shapely.geometry import Point, box
from shapely.geometry.base import BaseGeometry

from earthgrep.concepts import Probe
from earthgrep.features import FeatureBuilder, Fetcher
from earthgrep.links import esri_chip_url, gmaps_link
from earthgrep.objects import DEFAULT_RULES, ObjectRules, iter_objects
from earthgrep.runlog import get_logger
from earthgrep_index.exact import ExactIndex
from earthgrep_index.layerview import Hits, LayerView, dequantise_rows, split_ids

log = get_logger("eval")
SIZE_CLASSES_HA = [(0, 5), (5, 20), (20, 100), (100, float("inf"))]
COUNT_THRESHOLDS = (0.85, 0.875, 0.9, 0.925)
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
    peak_id: int = -1  # true site under the peak cell (-1: none)
    peak_dont_care: bool = False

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


TRUTHS = ("uspvdb", "osm", "union")


def load_truth(labels_dir: Path, kind: str, states: list[str]) -> tuple[gpd.GeoDataFrame, str]:
    """Truth sites with registry columns (state, year, name, cap_ac_mw, area_ha, geometry) and a label for reports.

    uspvdb: the registry. osm: OSM ground-mounted solar sites (labels osm); a site without start_date takes the
    earliest year of any registry site it overlaps, so new registered sites stay don't-care. union: all registry sites
    plus the OSM sites that touch no registry footprint of any year (registry gaps: < 1 MW, missing, newer).
    """
    files = sorted((Path(labels_dir) / "uspvdb").glob("*.parquet"))
    if not files:
        raise FileNotFoundError("no USPVDB labels; run: python -m earthgrep_labels registry --name uspvdb")
    reg = gpd.read_parquet(files[-1]).assign(source="uspvdb")
    if kind == "uspvdb":
        return reg, f"USPVDB ({files[-1].stem})"
    osm = load_osm(labels_dir, states)
    hits = gpd.sjoin(osm.to_crs(5070), reg[["year", "geometry"]].to_crs(5070), predicate="intersects", how="left")
    reg_year = hits.groupby(level=0)["year_right"].min()
    touches = hits["index_right"].notna().groupby(level=0).any()
    if kind == "osm":
        osm["year"] = osm["year"].fillna(reg_year)
        return gpd.GeoDataFrame(osm, geometry="geometry", crs=4326), "OpenStreetMap ground-mounted solar"
    if kind == "union":
        extra = osm[~touches.reindex(osm.index, fill_value=False)]
        union = pd.concat([reg, extra], ignore_index=True)
        return gpd.GeoDataFrame(union, crs=4326), f"USPVDB ({files[-1].stem}) + OSM-only sites"
    raise ValueError(f"unknown truth {kind!r}; choose from {TRUTHS}")


def load_osm(labels_dir: Path, states: list[str]) -> gpd.GeoDataFrame:
    """OSM ground-mounted solar sites of these states as written by `labels osm` (year = OSM start_date or NaN)."""
    paths = [Path(labels_dir) / "osm" / "solar" / f"{s}.parquet" for s in states]
    if missing := [p.stem for p in paths if not p.exists()]:
        raise FileNotFoundError(f"no OSM solar labels for {missing}; run: python -m earthgrep_labels osm --states ...")
    osm = gpd.GeoDataFrame(pd.concat([gpd.read_parquet(p) for p in paths], ignore_index=True), crs=4326)
    osm["source"] = "osm"
    return osm


def _burn(pairs: list[tuple[BaseGeometry, int]], shape: tuple[int, int], transform: object, dtype: str) -> np.ndarray:
    """Rasterize (geometry, value) pairs onto a tile grid; an empty list gives zeros (rasterio rejects it)."""
    if not pairs:
        return np.zeros(shape, dtype)
    return rasterize(pairs, out_shape=shape, transform=transform, fill=0, dtype=dtype)


def tiles_for(layer: LayerView, geom: BaseGeometry) -> list[int]:
    """Tiles whose WGS84 bounding box touches the outline (a state's search region)."""
    return [i for i, t in enumerate(layer.tiles) if geom.intersects(box(*t.wgs84_bounds()))]


Scorer = Callable[[int], np.ndarray]  # tile number -> (H*W,) float32 scores, -inf for masked cells


def cosine_scorer(layer: LayerView, q: np.ndarray) -> Scorer:
    """Similarity to a query vector (the mean-of-seeds baseline)."""
    exact = ExactIndex(layer)
    return lambda t: exact.tile_scores(t, q)


def probe_scorer(layer: LayerView, probe: Probe, fetch: Fetcher | None = None) -> Scorer:
    """Probe logit per cell; masked cells stay -inf. Logits, not probabilities: in float32 the probability rounds to
    exactly 1 above a logit of ~17, which made hundreds of confident MLP objects tie at the top (test 11).
    A logistic probe on the cell's own vector is one matrix product per tile (fast path); anything else goes through
    earthgrep.features, exactly as in training."""
    if probe.is_linear and probe.features == ["l80"]:
        exact = ExactIndex(layer)
        w, b = probe.linear_weights()

        def linear(t: int) -> np.ndarray:
            logits = exact.tile_scores(t, w)
            return logits + np.float32(b)  # -inf stays -inf

        return linear
    fb = FeatureBuilder(layer.layer_dir.parent, probe.features, base_m=layer.level_m, fetch=fetch)

    def general(t: int) -> np.ndarray:
        feats, valid = fb.tile(layer.tiles[t])
        out = np.full(len(valid), -np.inf, np.float32)
        out[valid] = probe.logit(feats[valid])
        return out

    return general


_NO_FLOOR = float(-np.finfo(np.float32).max)  # above -inf, so masked cells never join an object


def _half_probability_cut(z: float) -> float:
    """Logit of (peak probability - 0.5): the test-9 rule "cells within 0.5 of the peak" on the logit scale."""
    p = 1 / (1 + np.exp(-z))
    return _NO_FLOOR if p <= 0.5 else float(np.log((p - 0.5) / (1.5 - p)))


def ann_scorer(
    layer: LayerView, search: Callable[[np.ndarray, int], Hits], probe: Probe, k: int
) -> tuple[Scorer, Hits]:
    """A linear probe answered by nearest-neighbour search: the probe's weight vector (normalised) is the query, the
    k best cells over the whole layer get their exact logit and every other cell -inf. Objects can then only grow from
    cells the ANN returned, which is what a search through the ANN tier would show (feasibility test 12).
    Ranking by x . w/|w| equals ranking by the logit x . w + b, so the ANN's inner-product metric fits."""
    w, b = probe.linear_weights()
    hits = search(w / np.linalg.norm(w), k)
    logits = layer.exact_scores(w, hits.ids) + np.float32(b)
    tiles, offs = split_ids(hits.ids)
    by_tile = {int(t): (offs[tiles == t], logits[tiles == t]) for t in np.unique(tiles)}

    def scorer(t: int) -> np.ndarray:
        meta = layer.tiles[t]
        out = np.full(meta.height * meta.width, -np.inf, np.float32)
        if t in by_tile:
            o, v = by_tile[t]
            out[o] = v
        return out

    return scorer, hits


def exact_top_scores(
    layer: LayerView, q: np.ndarray, k: int, workers: int = 8, tile_nos: list[int] | None = None
) -> np.ndarray:
    """The k best exact scores x . q over the layer (or these tiles), descending. Streams tiles and keeps one array of
    k floats, so k can be in the millions (ExactIndex.search keeps k candidates per tile)."""
    exact = ExactIndex(layer)
    best = np.empty(0, np.float32)
    with ThreadPoolExecutor(workers) as pool:
        tiles = range(len(layer.tiles)) if tile_nos is None else tile_nos
        for s in pool.map(lambda t: exact.tile_scores(t, q), tiles):
            s = s[np.isfinite(s)]
            best = np.concatenate([best, s if len(s) <= k else np.partition(s, -k)[-k:]])
            if len(best) > k:
                best = np.partition(best, -k)[-k:]
    return np.sort(best)[::-1]


# Objects from probe logits: cells within 0.5 probability of the peak (logit >= 0 for a confident peak),
# gaps <= 500 m bridged.
PROBE_RULES = ObjectRules(cut=_half_probability_cut)


def evaluate_state(
    layer: LayerView,
    scorer: Scorer,
    state: str,
    state_geom: BaseGeometry,
    registry: gpd.GeoDataFrame,
    year: int,
    seed_points: list[tuple[float, float]],
    k_max: int | None = None,
    rules: ObjectRules = DEFAULT_RULES,
    count_thresholds: tuple[float, ...] = (0.85, 0.875, 0.9, 0.925),
) -> dict:
    reg = registry[registry.state == state].reset_index(drop=True)
    seeds = gpd.GeoSeries([Point(lon, lat) for lat, lon in seed_points], crs=4326)
    is_seed = reg.geometry.apply(lambda g: bool(seeds.intersects(g).any())) if len(seeds) else False
    dont_care = (reg.year >= year) | is_seed
    true = reg[~dont_care]
    n_true = len(true)
    k_max = k_max or max(1000, 3 * n_true)

    tiles = tiles_for(layer, state_geom)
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
        s = scorer(t).reshape(shape)
        s[~inside] = -np.inf
        grids[t] = s
        true_r[t] = _burn([(g, int(i) + 1) for g, i in zip(tg, true.index, strict=True)], shape, tf, "int32")
        dc_r[t] = _burn([(g, 1) for g in dg], shape, tf, "uint8")
    log.info("scored", extra={"state": state, "tiles": len(grids), "true": n_true, "dont_care": int(dont_care.sum())})

    # Global candidate band: objects are grown down to the score of the (k_max * CELLS_PER_OBJECT)-th best cell.
    m = k_max * CELLS_PER_OBJECT
    pool = np.concatenate([np.partition(g.ravel(), -min(m, g.size))[-min(m, g.size) :] for g in grids.values()])
    pool = pool[np.isfinite(pool)]
    # no scored cell at all (e.g. an ANN top K with nothing in this state): no objects, recall 0, precision n/a
    t_band = float(np.partition(pool, -min(m, pool.size))[-min(m, pool.size)]) if pool.size else float("inf")

    objs: list[Obj] = []
    level = layer.level_m
    for t, g in grids.items():
        for o in iter_objects(g.copy(), n=10**9, cell_m=level, rules=rules):
            if o["max"] < t_band:
                break
            rows, cols = o["rows"], o["cols"]
            hit = set(true_r[t][rows, cols].tolist()) - {0}
            pr, pc = o["r"], o["c"]
            objs.append(
                Obj(t, pr, pc, o["max"], o["area_ha"], {i - 1 for i in hit},
                    dont_care=not hit and bool(dc_r[t][rows, cols].any()),
                    peak_id=int(true_r[t][pr, pc]) - 1, peak_dont_care=bool(dc_r[t][pr, pc]))
            )  # fmt: skip
    ranked = sorted((o for o in objs if not o.dont_care), key=lambda o: -o.score)
    strict = sorted((o for o in objs if o.peak_id >= 0 or not o.peak_dont_care), key=lambda o: -o.score)
    log.info("objects", extra={"state": state, "objects": len(ranked), "band": round(t_band, 4)})

    def recall_at(k: int, subset: np.ndarray | None = None) -> float:
        found = set().union(*(o.true_ids for o in ranked[:k])) if ranked else set()
        pool_ids = set(true.index if subset is None else true.index[subset])
        return round(len(found & pool_ids) / max(1, len(pool_ids)), 4)

    def cap_recall_at(k: int) -> float | None:
        """None when the truth set has no capacities (OSM)."""
        cap = true.cap_ac_mw.fillna(0)
        if cap.sum() <= 0:
            return None
        found = set().union(*(o.true_ids for o in ranked[:k])) if ranked else set()
        return round(float(cap[list(found & set(true.index))].sum() / cap.sum()), 4)

    def strict_recall_at(k: int) -> float:
        return round(len({o.peak_id for o in strict[:k]} - {-1}) / max(1, n_true), 4)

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
        "strict": {
            "precision": {
                k: round(float(np.mean([o.peak_id >= 0 for o in strict[:k]])), 4) if strict[:k] else None for k in ks_p
            },
            "recall": {k: strict_recall_at(k) for k in ks_r},
        },
        "median_area_ha_top100": round(float(np.median([o.area_ha for o in ranked[:100]])), 1) if ranked else None,
        "counts": {f"{t:g}": sum(o.score >= t for o in ranked) for t in count_thresholds},
        "objects": [(round(o.score, 4), o.tp) for o in ranked],  # for threshold selection
        "top": [
            {
                "rank": i + 1,
                "score": round(o.score, 4),
                "tp": o.tp,
                "peak_tp": o.peak_id >= 0,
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


def report_md(
    results: list[dict], title: str, query: str, year: int, level_m: int, count_at: float, truth: str = "USPVDB"
) -> str:
    """title: what was scored (e.g. "mean of 8 seeds"); query: one sentence on how; count_at: threshold for counts."""
    key = f"{count_at:g}"
    lines = [
        f"# Solar search vs {truth}: {title}, {year}, l{level_m}",
        "",
        f"{query} Truth = {truth} sites operating before {year} (or of unknown year), footprints buffered by one "
        f"cell; sites from {year} on and any seed facilities are don't-care.",
        "",
        "| state | true sites | P@10 | P@30 | P@100 | P@k (k) | R@100 | R@n | R@3n | capacity R@3n "
        f"| objects ≥ {key} |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        p, rc, n = r["precision"], r["recall"], r["n_true"]
        cap = "n/a" if r["capacity_recall_at_3n"] is None else r["capacity_recall_at_3n"]
        lines.append(
            f"| {r['state']} | {n} | {p.get(10)} | {p.get(30)} | {p.get(100)} | {p.get(r['precision_main_k'])} "
            f"({r['precision_main_k']}) | {rc.get(100)} | {rc.get(n)} | {rc.get(3 * n)} | {cap} "
            f"| {r['counts'].get(key)} |"
        )
    lines += [
        "",
        "Strict: an object counts only if its peak cell is in a true footprint, and finds only that site "
        "(median area = median size of the top 100 objects):",
        "",
        "| state | P@10 | P@30 | P@100 | R@n | R@3n | median ha (top 100) |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        sp, sr, n = r["strict"]["precision"], r["strict"]["recall"], r["n_true"]
        lines.append(
            f"| {r['state']} | {sp.get(10)} | {sp.get(30)} | {sp.get(100)} | {sr.get(n)} | {sr.get(3 * n)} "
            f"| {r['median_area_ha_top100']} |"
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
