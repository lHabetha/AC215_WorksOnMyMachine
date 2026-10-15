import geopandas as gpd
import numpy as np
import pytest
from affine import Affine
from pyproj import Transformer
from shapely.geometry import Point, box

from earthgrep.aef import quantise
from earthgrep.layers import TileMeta, write_tile
from earthgrep.testing import unit
from earthgrep_eval import registry_eval
from earthgrep_index.layerview import LayerView

SIZE, LEVEL, EPSG = 64, 80, 32614  # zone 14N (Texas)
TF = (80.0, 0.0, 600_160.0, 0.0, 80.0, 3_520_000.0)  # south-up, like the AEF tiles


def _blob_polygon(r0, c0, n):
    """WGS84 box around the n x n block of stored cells starting at array position (r0, c0)."""
    (xa, ya), (xb, yb) = Affine(*TF) @ (c0, r0), Affine(*TF) @ (c0 + n, r0 + n)
    lon, lat = Transformer.from_crs(EPSG, 4326, always_xy=True).transform([xa, xb], [ya, yb])
    return box(min(lon), min(lat), max(lon), max(lat))


def _scene(tmp_path):
    rng = np.random.default_rng(0)
    target, other = unit(rng.normal(size=64)), unit(rng.normal(size=64))
    vecs = unit(rng.normal(size=(SIZE, SIZE, 64)))
    vecs[5:9, 5:9] = unit(target + 0.05 * rng.normal(size=(4, 4, 64)))  # registered solar site, matched
    vecs[30:34, 30:34] = unit(target + 0.08 * rng.normal(size=(4, 4, 64)))  # look-alike on a 2024 (don't-care) site
    vecs[40:44, 50:54] = unit(target + 0.08 * rng.normal(size=(4, 4, 64)))  # look-alike, in no registry: a FP
    vecs[50:54, 10:14] = unit(other + 0.05 * rng.normal(size=(4, 4, 64)))  # registered, does not look like the query
    meta = TileMeta("t", 2024, LEVEL, EPSG, "14N", TF, SIZE, SIZE, SIZE * SIZE, "synthetic")
    write_tile(tmp_path, meta, quantise(vecs))
    registry = gpd.GeoDataFrame(
        {"name": ["A", "B", "New"], "state": "TX", "year": [2019, 2020, 2024], "cap_ac_mw": [5.0, 50.0, 1.0],
         "area_ha": [10.0, 10.0, 1.0]},
        geometry=[_blob_polygon(5, 5, 4), _blob_polygon(50, 10, 4), _blob_polygon(30, 30, 4)],
        crs=4326,
    )  # fmt: skip
    return LayerView(tmp_path), target.astype(np.float32), registry


def test_precision_recall_on_planted_sites(tmp_path):
    layer, q, registry = _scene(tmp_path)
    state = box(*layer.tiles[0].wgs84_bounds()).buffer(0.1)
    r = registry_eval.evaluate_state(
        layer, registry_eval.cosine_scorer(layer, q), "TX", state, registry, 2024, seed_points=[], k_max=5
    )
    assert r["n_true"] == 2  # "New" (2024) is don't-care
    assert r["top"][0]["tp"] is True  # site A ranks first
    assert r["top"][0]["facility"] == ["A"]

    def near(h, poly):
        return poly.buffer(0.002).contains(Point(h["lon"], h["lat"]))

    assert not any(near(h, _blob_polygon(30, 30, 4)) for h in r["top"])  # don't-care: dropped, not a FP
    assert any(not h["tp"] and near(h, _blob_polygon(40, 50, 4)) for h in r["top"])  # unregistered look-alike: FP
    assert r["recall"][r["n_true"]] == 0.5  # A found, B (different vectors) not


def test_seed_facility_is_dont_care(tmp_path):
    layer, q, registry = _scene(tmp_path)
    state = box(*layer.tiles[0].wgs84_bounds()).buffer(0.1)
    c = registry.geometry[0].centroid
    r = registry_eval.evaluate_state(
        layer, registry_eval.cosine_scorer(layer, q), "TX", state, registry, 2024, seed_points=[(c.y, c.x)], k_max=5
    )
    assert r["n_true"] == 1  # only B remains
    assert r["top"][0]["facility"] == []  # A is excluded, so no TP at rank 1


def test_report_renders(tmp_path):
    layer, q, registry = _scene(tmp_path)
    state = box(*layer.tiles[0].wgs84_bounds()).buffer(0.1)
    r = registry_eval.evaluate_state(
        layer, registry_eval.cosine_scorer(layer, q), "TX", state, registry, 2024, seed_points=[], k_max=5
    )
    md = registry_eval.report_md([r], "mean of 1 seeds", "Score = cosine.", 2024, 80, 0.9)
    assert "| TX | 2 |" in md
    assert "USPVDB" in md


def test_probe_scorer_ranks_like_the_planted_site(tmp_path):
    from earthgrep.concepts import Probe

    layer, q, registry = _scene(tmp_path)
    probe = Probe.logistic("solar_farm", (12 * q).tolist(), bias=-9.0, threshold=0.5)
    state = box(*layer.tiles[0].wgs84_bounds()).buffer(0.1)
    scorer = registry_eval.probe_scorer(layer, probe)
    s = scorer(0)
    assert np.max(s[np.isfinite(s)]) > 2.2 > np.median(s[np.isfinite(s)])  # logits: p > 0.9 at the site
    r = registry_eval.evaluate_state(
        layer,
        scorer,
        "TX",
        state,
        registry,
        2024,
        [],
        k_max=5,
        rules=registry_eval.PROBE_RULES,
        count_thresholds=(0.0,),
    )
    assert r["top"][0]["facility"] == ["A"]
    assert r["counts"]["0"] >= 1
    assert r["top"][0]["peak_tp"]
    assert r["strict"]["recall"][5] > 0
    assert r["median_area_ha_top100"] > 0


def test_probe_objects_rank_by_logit_beyond_float32_saturation():
    """Two confident peaks (p rounds to 1.0 in float32) keep their order; members follow the half-probability rule."""
    from earthgrep.objects import iter_objects

    g = np.full((40, 40), -5.0, np.float32)
    g[5:8, 5:8], g[6, 6] = 1.0, 20.0  # object 1: peak 20, members p >= 0.5 (logit >= 0)
    g[30:33, 30:33], g[31, 31] = 0.5, 25.0  # object 2: higher peak
    g[0, 0] = -np.inf
    objs = list(iter_objects(g, n=2, cell_m=80, rules=registry_eval.PROBE_RULES))
    assert [o["max"] for o in objs] == [25.0, 20.0]
    assert [len(o["rows"]) for o in objs] == [9, 9]
    assert registry_eval._half_probability_cut(0.0) < -1e30  # p = 0.5 peak: no floor, but masked cells stay out
    assert abs(registry_eval._half_probability_cut(np.log(0.9 / 0.1)) - np.log(0.4 / 0.6)) < 1e-9


def test_load_truth_osm_and_union(tmp_path):
    reg = gpd.GeoDataFrame(
        {"name": ["old", "new"], "state": "TX", "year": [2019, 2024], "cap_ac_mw": [5.0, 9.0], "area_ha": [4.0, 4.0]},
        geometry=[box(-100, 30, -99.99, 30.01), box(-99.9, 30, -99.89, 30.01)],
        crs=4326,
    )
    (tmp_path / "uspvdb").mkdir()
    reg.to_parquet(tmp_path / "uspvdb" / "v4.parquet")
    osm = gpd.GeoDataFrame(
        {"name": [None, None, "only"], "state": "TX", "year": [float("nan")] * 3, "cap_ac_mw": float("nan"),
         "area_ha": 4.0},
        geometry=[box(-100, 30, -99.995, 30.005), box(-99.9, 30, -99.895, 30.005), box(-99.5, 30, -99.49, 30.01)],
        crs=4326,
    )  # fmt: skip
    (tmp_path / "osm" / "solar").mkdir(parents=True)
    osm.to_parquet(tmp_path / "osm" / "solar" / "TX.parquet")

    o, label = registry_eval.load_truth(tmp_path, "osm", ["TX"])
    assert "OpenStreetMap" in label
    assert o.year.tolist()[:2] == [2019, 2024]  # unknown years taken from the registry site they overlap
    assert np.isnan(o.year.iloc[2])  # OSM-only, no date: counts as true
    u, _ = registry_eval.load_truth(tmp_path, "union", ["TX"])
    assert sorted(u.source) == ["osm", "uspvdb", "uspvdb"]
    assert u.loc[u.source == "osm", "name"].tolist() == ["only"]
    with pytest.raises(FileNotFoundError, match="labels osm"):
        registry_eval.load_truth(tmp_path, "osm", ["NC"])


def test_ann_scorer_keeps_only_returned_cells_with_exact_logits(tmp_path):
    from earthgrep.concepts import Probe
    from earthgrep_index.exact import ExactIndex

    layer, q, registry = _scene(tmp_path)
    probe = Probe.logistic("solar_farm", (12 * q).tolist(), bias=-9.0, threshold=0.5)
    scorer, hits = registry_eval.ann_scorer(layer, ExactIndex(layer).search, probe, k=40)
    full = registry_eval.probe_scorer(layer, probe)
    n = 0
    for t in range(len(layer.tiles)):
        s, ref = scorer(t), full(t)
        ok = np.isfinite(s)
        n += int(ok.sum())
        np.testing.assert_allclose(s[ok], ref[ok], rtol=1e-5, atol=1e-5)
    assert n == len(hits.ids) == 40
    state = box(*layer.tiles[0].wgs84_bounds()).buffer(0.1)
    r = registry_eval.evaluate_state(
        layer,
        scorer,
        "TX",
        state,
        registry,
        2024,
        [],
        k_max=5,
        rules=registry_eval.PROBE_RULES,
        count_thresholds=(0.0,),
    )
    assert r["top"][0]["facility"] == ["A"]


def test_state_without_scored_cells_has_no_objects(tmp_path):
    layer, _, registry = _scene(tmp_path)
    state = box(*layer.tiles[0].wgs84_bounds()).buffer(0.1)
    r = registry_eval.evaluate_state(
        layer, lambda t: np.full(layer.tiles[t].height * layer.tiles[t].width, -np.inf, np.float32), "TX", state,
        registry, 2024, [], k_max=5, rules=registry_eval.PROBE_RULES, count_thresholds=(0.0,),
    )  # fmt: skip
    assert r["objects_in_band"] == 0
    assert r["precision"][10] is None
    assert r["recall"][5] == 0


def test_exact_top_scores_matches_full_sort(tmp_path):
    from earthgrep_index.exact import ExactIndex

    layer, q, _ = _scene(tmp_path)
    allv = np.concatenate([ExactIndex(layer).tile_scores(t, q) for t in range(len(layer.tiles))])
    allv = np.sort(allv[np.isfinite(allv)])[::-1]
    np.testing.assert_allclose(registry_eval.exact_top_scores(layer, q, 50, workers=2), allv[:50])
