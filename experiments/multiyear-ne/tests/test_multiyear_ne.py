import json

import numpy as np
import pytest
import shapely

from earthgrep.grid import Cell, pack, unpack
from multiyear_ne import layers
from multiyear_ne.first import auc, build_year
from multiyear_ne.score import region_scores
from multiyear_ne.truth import zone_cells


def write_shard(d, region, clusters):
    """clusters: list of (int8 vectors [n, 64], uint64 ids [n]) in cluster order, in the build's format."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(json.dumps({"regions": {region: {"cells": sum(len(i) for _, i in clusters)}}}))
    off, rows, buf = 0, [], bytearray()
    for v, ids in clusters:
        rows.append((off, len(ids)))
        buf += v.astype(np.int8).tobytes() + ids.astype("<u8").tobytes()
        off += len(ids) * 72
    (d / f"{region}.bin").write_bytes(bytes(buf))
    np.array(rows, dtype="<u8").tofile(d / f"{region}.offsets")


@pytest.fixture
def two_years(tmp_path, monkeypatch):
    rng = np.random.default_rng(0)
    ids = np.array([50, 10, 40, 20, 30], dtype=np.uint64)
    vecs = rng.integers(-127, 128, size=(5, 64)).astype(np.int8)
    # 2017: clusters {0: rows 0-1, 1: empty, 2: rows 2-4}; 2018: another order, same cells
    write_shard(tmp_path / "l40-2017" / "b1", "US-RI", [(vecs[:2], ids[:2]), (vecs[:0], ids[:0]), (vecs[2:], ids[2:])])
    p = [4, 0, 3, 1, 2]
    write_shard(tmp_path / "l40-2018" / "b2", "US-RI", [(vecs[p][:3], ids[p][:3]), (vecs[p][3:], ids[p][3:])])
    monkeypatch.setattr(layers, "INDEX", tmp_path)
    return ids, vecs


def test_shard_sorted_and_gather_agree_across_years(two_years):
    ids, vecs = two_years
    a_ids, a_vecs = layers.Shard(2017, "US-RI").sorted()
    b_ids, b_vecs = layers.Shard(2018, "US-RI").sorted()
    order = np.argsort(ids)
    assert np.array_equal(a_ids, ids[order])
    assert np.array_equal(a_ids, b_ids)
    assert np.array_equal(a_vecs, vecs[order])
    assert np.array_equal(b_vecs, vecs[order])
    g_ids, g_vecs = layers.Shard(2018, "US-RI").gather(np.array([30, 10, 99], dtype=np.uint64))
    assert g_ids.tolist() == [10, 30]
    assert np.array_equal(g_vecs, vecs[[1, 4]])


def test_region_scores_match_dense(two_years):
    from earthgrep.aef import decode

    ids, vecs = two_years
    q = np.ones(64, dtype=np.float32) / 8
    s_ids, s = region_scores(layers.Shard(2018, "US-RI"), q)
    order = np.argsort(ids)
    assert np.array_equal(s_ids, ids[order])
    assert np.allclose(s, decode(vecs[order]) @ q, atol=1e-6)


def test_zone_cells_centres_inside():
    # an 80 m x 80 m square aligned with the 40 m grid: exactly 4 cells
    x0, y0 = 160 + 40 * 7000, 40 * 115000
    sq = shapely.box(x0, y0, x0 + 80, y0 + 80)
    got = {unpack(int(i)) for i in zone_cells(sq, 19)}
    assert got == {Cell(19, False, 40, 115000 + r, 7000 + c) for r in (0, 1) for c in (0, 1)}
    # a sliver with no cell centre inside falls back to the cell under its representative point
    sliver = shapely.box(x0 + 1, y0 + 1, x0 + 3, y0 + 3)
    assert zone_cells(sliver, 19).tolist() == [pack(Cell(19, False, 40, 115000, 7000))]


def test_auc_and_build_year():
    assert auc(np.array([3.0, 4.0]), np.array([1.0, 2.0])) == 1.0
    assert auc(np.array([1.0]), np.array([1.0])) == 0.5
    line = np.full(9, 0.5)
    assert build_year(np.array([0.1, 0.2, 0.6, 0.4, 0.7, 0.8, 0.9, 0.9, 0.9]), line) == 2021
    assert build_year(np.full(9, 0.9), line) == 2017
    assert build_year(np.array([0.9] * 8 + [0.1]), line) is None


def test_drift_identical_and_opposite():
    from multiyear_ne.drift import summarise

    rng = np.random.default_rng(1)
    a = rng.integers(-127, 128, size=(10, 64)).astype(np.int8)
    s = summarise(a, a.copy())
    assert s["identical"] == 10
    assert s["pct"]["1"] > 0.9999
    neg = summarise(a, (-a.astype(np.int16)).astype(np.int8))
    assert neg["mean"] < -0.9999
    assert sum(neg["hist"]) == 10


def test_keyframe_ranked_and_recalls(monkeypatch):
    from multiyear_ne import keyframe

    monkeypatch.setattr(keyframe, "KS", (2, 4))
    x = np.array([0.1, 0.9, 0.5, 0.7, 0.3, 0.8])
    r = keyframe.ranked(x, 4)
    assert r.tolist() == [1, 5, 3, 2]
    assert keyframe.recalls(r, np.array([1, 3, 5, 0])) == {"2": 0.5, "4": 0.75}


def test_plot_keyframe_merges_thresholds():
    from multiyear_ne.plot_keyframe import merge

    def run(run_id, taus):
        return {
            "run_id": run_id,
            "score_run": "s",
            "queries": ["solar"],
            "taus": taus,
            "years": {"2024": {"kept": {str(t): t for t in taus}, "queries": {"solar": {str(t): t for t in taus}}}},
            "solar_change": {"exact": 0, **{str(t): t for t in taus}},
        }

    d = merge([run("a", [0.9, 0.98]), run("b", [0.96])])
    assert d["taus"] == [0.9, 0.96, 0.98]
    assert list(d["solar_change"]) == ["exact", "0.9", "0.96", "0.98"]
    assert d["years"]["2024"]["queries"]["solar"]["0.96"] == 0.96
    assert d["run_id"] == "a + b"
    other = run("c", [0.97]) | {"score_run": "t"}
    with pytest.raises(SystemExit):
        merge([run("a", [0.9]), other])


def test_forest_zones_centres_and_cell_truth():
    from multiyear_ne import forest

    cells = [Cell(19, False, 40, 120_000, 7_000), Cell(18, False, 40, 115_000, 9_000), Cell(19, False, 40, 1, 2)]
    ids = np.array([pack(c) for c in cells], dtype=np.uint64)
    got = {}
    for pos, epsg, x, y in forest.zones(ids):
        for p, xx, yy in zip(pos, x, y, strict=True):
            got[int(p)] = (epsg, xx, yy)
    for i, c in enumerate(cells):
        assert got[i] == (c.epsg, *c.centre_xy())

    class Fake:
        """Loss year from the sample's order within a cell: 21, 21, 22, 22, 0 for cell 0; nothing for the others."""

        def __init__(self):
            self.k = 0

        def sample(self, lon, lat):
            years = [21, 21, 22, 22, 0][self.k]
            self.k += 1
            n = len(lon)
            ly = np.zeros(n, np.uint8)
            ly[0] = years
            return {"lossyear": ly, "treecover2000": np.full(n, 80, np.uint8)}

    t = forest.cell_truth(Fake(), ids[:1])
    assert t["loss_n"].tolist() == [4]
    assert t["lossyear"].tolist() == [21]  # tie between 2021 and 2022 goes to the earliest
    assert t["tc2000"].tolist() == [80]
    assert forest.lost(t, 2020, 2025).tolist() == [True]
    assert forest.lost(t, 2021, 2025).tolist() == [False]
    assert forest.stable(t).tolist() == [False]


def test_nlcd_mode5_and_tasks():
    from multiyear_ne import nlcd

    s = np.array([[41, 22, 22, 41, 81], [41, 22, 41, 22, 81], [82, 82, 23, 23, 23]], np.uint8)
    assert nlcd.mode5(s).tolist() == [41, 41, 23]  # a tie goes to the centre (sample 0)

    def row(*c):
        return list(c)

    #           2017 ... 2025
    cls = np.array(
        [
            row(41, 41, 41, 22, 22, 22, 22, 22, 22),  # forest -> developed 2020: T5 new
            row(22, 22, 22, 22, 22, 22, 22, 22, 22),  # always developed: stable
            row(41, 41, 41, 41, 41, 41, 41, 41, 22),  # developed only in 2025 (y = B): don't-care
            row(41, 41, 22, 41, 22, 22, 22, 22, 22),  # flickers in 2019, developed from 2021: new, y = 2021
            row(81, 81, 81, 81, 82, 82, 23, 23, 23),  # farm in 2021/2022 -> developed 2023: T5 and T6 new
            row(81, 81, 81, 81, 81, 81, 81, 81, 81),  # stable farm, never developed
            row(21, 21, 22, 22, 22, 22, 22, 22, 22),  # lawn in 2017: not T5 new
        ],
        np.uint8,
    )
    t = nlcd.tasks(cls)
    assert t["t5_new"].tolist() == [True, False, False, True, True, False, False]
    assert t["t5_stable"].tolist() == [False, True, False, False, False, False, False]
    assert t["t5_never"].tolist() == [False, False, False, False, False, True, False]
    assert t["t6_new"].tolist() == [False, False, False, False, True, False, False]
    assert t["t6_stable_farm"].tolist() == [False, False, False, False, False, True, False]
    _, y = nlcd.became_developed(cls, 2017, 2025)
    assert y.tolist()[:5] == [2020, 2017, 2025, 2021, 2023]


def test_change_methods_and_metrics(monkeypatch):
    from multiyear_ne import change

    # 4 cells; scores [len(YS)=4 years, 3 concepts, n]; concept 1 = developed, 2 = farmland
    s = np.zeros((4, 3, 4), np.float32)
    s[:, 1] = [[0.1, 0.8, 0.1, 0.2], [0.1, 0.8, 0.1, 0.2], [0.1, 0.8, 0.1, 0.2], [0.9, 0.8, 0.1, 0.9]]
    s[:, 2] = [[0.9, 0.1, 0.9, 0.2], [0.9, 0.1, 0.9, 0.2], [0.9, 0.1, 0.9, 0.2], [0.1, 0.1, 0.9, 0.2]]
    cos = np.array([[0.5, 0.99, 0.99, 0.6]] * 3, np.float32)  # cos(v_Y, v_2025)
    lines = {c: {y: 0.5 for y in change.YS} for c in change.CONCEPTS}
    m = change.methods("T6", s, cos, lines, None)
    assert np.allclose(m["delta"], [0.8, 0.0, 0.0, 0.7])
    assert m["prior"].tolist()[:3] == pytest.approx([0.8, change.OFF, 0.0])  # cell 1 was not farmland in A
    assert m["prior_gated"].tolist() == pytest.approx([0.8, change.OFF, change.OFF, change.OFF])
    assert np.allclose(m["generic"], [0.5, 0.01, 0.01, 0.4])
    # keyframe 0.95: cells 1 and 2 are not stored for A, so A takes the 2025 vector: no change there
    k = change.methods("T6", s, cos, lines, 0.95)
    assert np.allclose(k["delta"], [0.8, 0.0, 0.0, 0.7])
    assert np.allclose(k["generic"], [0.5, 0.0, 0.0, 0.4])
    # T4 is a loss of forest (concept 0) between 2020 and 2025
    s[:, 0] = [[0.9, 0.9, 0.2, 0.9]] * 3 + [[0.1, 0.9, 0.2, 0.9]]
    t4 = change.methods("T4", s, cos, lines, None)
    assert np.allclose(t4["delta"], [0.8, 0.0, 0.0, 0.0])
    assert t4["delta_gated"][2] == change.OFF  # not forest in 2020

    monkeypatch.setattr(change, "KS", (1, 2))
    lab = np.array([1, 2, 0, 3], np.int8)
    r = change.metrics(np.array([0.9, 0.1, 0.5, 0.2], np.float32), lab, ("a", "b"), np.random.default_rng(0))
    assert r["auc"] == {"a": 1.0, "b": 1.0}
    assert r["precision"] == {"1": 1.0, "2": 0.5}
    assert r["recall_at_p"] == 1.0


def test_t6_isolated():
    from multiyear_ne.t6 import isolated

    cells = [Cell(19, False, 40, 100, 100), Cell(19, False, 40, 101, 101), Cell(19, False, 40, 200, 200)]
    ids = np.sort(np.array([pack(c) for c in cells], dtype=np.uint64))
    assert isolated(ids).tolist() == [False, False, True]  # diagonal neighbours count


def test_kfserve_build_and_search_match_full(tmp_path, monkeypatch):
    from earthgrep_search.index import Scanner, load_build, resolve_build_dir
    from multiyear_ne import kfserve

    rng = np.random.default_rng(1)
    ids = np.array([11, 12, 13, 14, 15, 16], dtype=np.uint64)
    key = rng.integers(-127, 128, size=(6, 64)).astype(np.int8)
    old = key.copy()
    old[[1, 4]] = rng.integers(-127, 128, size=(2, 64))  # two cells changed between 2024 and 2025
    for year, v, bid in ((2024, old, "b24"), (2025, key, "b25")):
        d = tmp_path / "index" / f"l40-{year}" / bid
        write_shard(d, "US-RI", [(v[:3], ids[:3]), (v[3:], ids[3:])])
        (d / "manifest.json").write_text(json.dumps({"build_id": bid, "k": 2, "regions": ["US-RI"]}))
        np.ones((2, 64), np.float32).tofile(d / "centroids.f32")
    monkeypatch.setattr(layers, "INDEX", tmp_path / "index")
    monkeypatch.setattr(kfserve, "KF", tmp_path / "kf")
    for name, value in (("YEARS", (2024, 2025)), ("KEY", 2025), ("NE", ("US-RI",)), ("TOP", 6), ("MIN_CELLS", 0)):
        monkeypatch.setattr(kfserve, name, value)
    monkeypatch.setattr(kfserve, "FRAC", 1.0)

    kfserve.build(0.99)
    delta = load_build(resolve_build_dir(tmp_path / "kf" / "tau99", "l40-2024"), "l40-2024")
    assert delta.cells == 2  # only the changed cells are stored
    stored = np.sort(layers.Shard(2024, "US-RI", index=tmp_path / "kf" / "tau99").ids())
    assert stored.tolist() == [12, 15]

    full24 = load_build(resolve_build_dir(tmp_path / "index", "l40-2024"), "l40-2024")
    full25 = load_build(resolve_build_dir(tmp_path / "index", "l40-2025"), "l40-2025")
    q = np.ones(64, np.float32) / 8
    f, _ = kfserve.search(full24, Scanner(full24, 1), q, 6)
    k, st = kfserve.search_kf((delta, Scanner(delta, 1)), (full25, Scanner(full25, 1)), stored, q)
    assert k[1].tolist() == f[1].tolist()
    assert np.allclose(k[0], f[0])
    assert st["dropped"] == 2


def test_roads_segment_cells_and_per_segment():
    import pandas as pd
    from pyproj import Transformer

    from multiyear_ne import roads

    # a 400 m east-west line in zone 19 crosses 10 or 11 cells of one row; a second line lies outside the table
    to_wgs = Transformer.from_crs(32619, 4326, always_xy=True)
    x0, y = 300_020.0, 4_700_020.0
    line = shapely.LineString([to_wgs.transform(x0, y), to_wgs.transform(x0 + 400, y)])
    far = shapely.LineString([to_wgs.transform(x0, y + 5_000), to_wgs.transform(x0 + 100, y + 5_000)])
    cols = np.arange(-2, 14) + int((x0 - 160) // 40)
    ids = roads.zone_ids(160 + cols * 40 + 20.0, np.full(len(cols), y), 19)

    class Table:
        def __init__(self):
            self.ids = np.sort(ids)
            self.cos = np.where(np.arange(len(ids)) % 2 == 0, 0.5, 0.99).astype(np.float32)
            self.cls_a = np.full(len(ids), 81, np.uint8)
            self.cls_b = np.where(self.cos < 0.9, 22, 81).astype(np.uint8)

        find = roads.CellTable.find

    t = Table()
    seg, pos, length = roads.segment_cells(np.array([line, far]), t)
    assert set(seg.tolist()) == {0}
    assert len(pos) == len(np.unique(pos))
    assert 10 <= len(pos) <= 11
    assert length[0] == pytest.approx(400, rel=0.01)
    out = roads.per_segment(seg, pos, 2, t)
    assert out.loc[1, "n"] == 0
    assert out.loc[0, "n"] == len(pos)
    assert 0.4 <= out.loc[0, "new_emb"] <= 0.6
    assert out.loc[0, "new_emb"] == out.loc[0, "new_nlcd"]
    assert out.loc[0, "min_cos"] == pytest.approx(0.5)
    df = pd.DataFrame({"cls": ["residential", "track"], "tiger": [False, True], "length_m": length}).join(out)
    s = roads.summary(df)
    assert s["all"]["segments"] == 2
    assert s["residential"]["km"] == pytest.approx(0.4, rel=0.01)


def test_gonogo_sites_and_labels():
    from multiyear_ne import gonogo

    head = pack(Cell(19, False, 40, 0, 0))
    cell = lambda r, c: np.uint64(head | (r << 24) | c)  # noqa: E731
    # two blobs: (10,10),(10,11),(11,12) connected diagonally; (20,20) alone
    ids = np.sort(np.array([cell(10, 10), cell(10, 11), cell(11, 12), cell(20, 20)], np.uint64))
    rank = np.array([0.5 if i != cell(11, 12) else 0.9 for i in ids], np.float32)
    rank[ids == cell(20, 20)] = 0.7
    peaks, best = gonogo.sites(ids, rank)
    assert peaks.tolist() == [int(cell(11, 12)), int(cell(20, 20))]
    assert best.tolist() == pytest.approx([0.9, 0.7])

    t = gonogo.Truth.__new__(gonogo.Truth)
    t.year = np.array([2020, 2015, 2018])
    t.cells = np.array([cell(11, 12), cell(20, 20), cell(30, 30)], np.uint64)
    t.fac = np.array([0, 1, 2])
    lab, fac = t.label(np.array([cell(11, 12), cell(20, 20), cell(30, 30), cell(40, 40)], np.uint64), 2018, 2023)
    assert lab.tolist() == [gonogo.NEW, gonogo.STABLE, gonogo.DROP, gonogo.OTHER]
    assert fac.tolist() == [0, -1, -1, -1]
    m = gonogo.metrics(lab, fac)
    assert m["sites"] == 3
    assert m["new_fac_100"] == 1
    assert m["stable_share_50"] == pytest.approx(1 / 3)


def test_history_configs_storage_and_masks():
    from multiyear_ne import history

    # 4 cells x 8 old years: cell 0 never moves, cell 1 moves once (a clear-cut), cell 2 moves in every year,
    # cell 3 moves a little in one year
    cos = np.full((8, 4), 0.995, np.float16)
    cos[3, 1] = 0.5
    cos[:, 2] = 0.8
    cos[5, 3] = 0.96
    spread = np.array([0.0, 0.05, 0.2, 0.01], np.float32)
    cfgs = history.configs(cos, spread, [0.03])
    h = cfgs["history-max-0.03"]
    assert h["cell"].tolist() == [False, True, True, True]
    assert h["cells"] == 4 + 8 * 3  # three cells keep all nine years
    k = cfgs["keyframe-0.97"]
    assert k["cells"] == 4 + 1 + 8 + 1 == history.keyframe_cells(cos, 0.97)  # only the moved (cell, year) pairs
    assert k["cells"] < h["cells"]  # same worst case, the per-cell rule always stores at least as much
    eq = cfgs["keyframe-eqstore-0.03"]
    assert eq["cells"] >= h["cells"]  # the smallest tau that stores as much as the history scheme
    assert history.keyframe_cells(cos, eq["tau"] - 1e-3) < h["cells"]
    assert cfgs["history-spread-0.03"]["cell"].sum() == 3  # spread keeps as many cells as max change
    assert history.stored(h, cos[0]).tolist() == [False, True, True, True]
    assert history.stored(k, cos[3]).tolist() == [False, True, True, False]


def test_tryit_query_flow(monkeypatch):
    import httpx
    from fastapi.testclient import TestClient

    monkeypatch.setenv("EG_TRYIT_WARM", "0")
    from multiyear_ne import tryit

    assert tryit.naip_years("gained", 2018, 2023) == (2018, 2023)
    assert tryit.naip_years("gained", 2020, 2025) == (2018, 2023)
    assert tryit.naip_years("year", 2019, 2019) == (2018, 2021)
    assert tryit.TAG_RE.match("leisure=golf_course")
    assert not tryit.TAG_RE.match("leisure=x'; drop table")

    rng = np.random.default_rng(0)
    base = rng.normal(size=(5, 64))

    def fake_vectors(year, ex):  # example 4 changed after 2018: it must be dropped for 2018 vs 2023
        out = []
        for i in range(len(ex.cells)):
            v = base[i] + (5 * rng.normal(size=64) if (i == 4 and year >= 2021) else 0)
            out.append((v / np.linalg.norm(v))[None, :].repeat(3, axis=0) + 0.01 * rng.normal(size=(3, 64)))
        return out

    ex = tryit.Examples(key="t", source="five test examples", regions=["US-RI"] * 5, cells=[[i] for i in range(5)])
    monkeypatch.setattr(tryit, "cell_vectors", fake_vectors)
    monkeypatch.setattr(tryit, "examples_for", lambda name, tag, regions: ex)
    sent = {}

    def fake_post(url, json, headers, timeout):
        sent.update(url=url, body=json)
        site = {
            "site_id": "l40-2023:123",
            "lon": -71.5,
            "lat": 41.7,
            "region": "US-RI",
            "change": 0.4,
            "score_from": 0.2,
            "score_to": 0.6,
            "conditions": [],
            "cell_count": 3,
            "area_m2": 4800.0,
        }
        return httpx.Response(200, json={"sites": [site], "stats": {"cells_scanned": 10, "candidates": 5, "kept": 2}})

    monkeypatch.setattr(tryit.httpx, "post", fake_post)

    class FakeLabels:
        def at(self, region, cell, years):
            return {"uspvdb_year": 2021, "nlcd": [[y, "crops"] for y in years]}

    monkeypatch.setattr(tryit, "labels", lambda: FakeLabels())
    with TestClient(tryit.app) as c:
        r = c.post(
            "/api/query",
            json={"concept": "solar", "kind": "gained", "year_from": 2018, "year_to": 2023, "regions": ["US-RI", "XX"]},
        )
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["examples"] == {"source": "five test examples", "kept": 4, "of": 5}
        assert sent["url"].endswith("/v1/change")
        b = sent["body"]
        assert (b["layer_from"], b["layer_to"], b["direction"], b["regions"]) == (
            "l40-2018",
            "l40-2023",
            "gained",
            ["US-RI"],
        )
        assert b["line_from"] == pytest.approx(d["lines"]["2018"], abs=1e-4)
        assert d["sites"][0]["cell"] == 123
        assert d["sites"][0]["uspvdb_year"] == 2021
        assert d["naip"] == [2018, 2023]
        r = c.post("/api/query", json={"concept": "solar", "kind": "year", "year_from": 2019, "regions": ["US-RI"]})
        assert sent["url"].endswith("/v1/search")
        assert sent["body"]["layer"] == "l40-2019"
        assert c.post("/api/query", json={"concept": "solar", "year_from": 2023, "year_to": 2018}).status_code == 422
        assert c.post("/api/query", json={"concept": "solar", "regions": ["US-TX"]}).status_code == 422
        assert "Multiyear try-it" in c.get("/").text


def test_historystore_build_change_and_year(tmp_path, monkeypatch):
    from earthgrep.aef import decode
    from multiyear_ne import historystore

    rng = np.random.default_rng(3)
    head = pack(Cell(19, False, 40, 0, 0))
    ids = np.array([head | (100_000 + 3 * i << 24) | (8_000 + 3 * i) for i in range(8)], np.uint64)
    key = rng.integers(-127, 128, size=(8, 64)).astype(np.int8)
    old = key.copy()
    old[[1, 4]] = rng.integers(-127, 128, size=(2, 64))  # two cells changed between 2024 and 2025
    for year, v, bid in ((2024, old, "b24"), (2025, key, "b25")):
        d = tmp_path / "index" / f"l40-{year}" / bid
        write_shard(d, "US-RI", [(v[:4], ids[:4]), (v[4:], ids[4:])])
        (d / "manifest.json").write_text(json.dumps({"build_id": bid, "k": 2, "regions": ["US-RI"]}))
        np.ones((2, 64), np.float32).tofile(d / "centroids.f32")
    monkeypatch.setattr(layers, "INDEX", tmp_path / "index")
    for name, value in (("INDEX", tmp_path / "index"), ("HIST", tmp_path / "hist"), ("CACHE", tmp_path / "rowidx"),
                        ("KEY", 2025), ("OLD", (2024,)), ("MIN_CELLS", 0), ("FRAC", 1.0)):  # fmt: skip
        monkeypatch.setattr(historystore, name, value)

    root = historystore.build(0.05, ["US-RI"])
    assert np.load(root / "US-RI.ids.npy").tolist() == sorted(ids[[1, 4]].tolist())
    assert np.load(root / "US-RI.2024.npy").shape == (2, 64)

    st = historystore.HistoryStore(root, processes=1)
    try:
        q = decode(key[4]).astype(np.float32)  # most like cell 4 in 2025
        s24, s25 = decode(old) @ q, decode(key) @ q
        line = float(np.median(np.concatenate([s24, s25])))
        got = st.change(q, 2024, 2025, "gained", line, line, ["US-RI"], [], k_sites=10, merge_m=0)
        want = {int(ids[i]) for i in range(8) if s25[i] >= line and s24[i] < line}  # stable cells never qualify
        assert {int(s["site_id"].split(":")[1]) for s in got["sites"]} == want
        for s in got["sites"]:
            i = int(np.flatnonzero(ids == np.uint64(s["site_id"].split(":")[1]))[0])
            assert s["change"] == pytest.approx(s25[i] - s24[i], abs=1e-5)
        yr = st.year(q, 2024, ["US-RI"], k_sites=8, merge_m=0)
        best = [int(s["site_id"].split(":")[1]) for s in yr["sites"]]
        assert best == [int(ids[i]) for i in np.argsort(-s24)]  # stable cells at 2025 = their 2024 vector here
    finally:
        st.close()
    historystore.add_key(0.05)  # the 2025 vectors as a file: same answer without the row-index join
    st = historystore.HistoryStore(root, processes=1)
    try:
        again = st.change(q, 2024, 2025, "gained", line, line, ["US-RI"], [], k_sites=10, merge_m=0)
        assert [s["site_id"] for s in again["sites"]] == [s["site_id"] for s in got["sites"]]
    finally:
        st.close()


def test_matched_keyframe_and_exact(tmp_path, monkeypatch):
    from earthgrep.aef import decode
    from multiyear_ne import historystore, matched

    rng = np.random.default_rng(5)
    head = pack(Cell(19, False, 40, 0, 0))
    ids = np.array([head | (100_000 + 3 * i << 24) | (8_000 + 3 * i) for i in range(8)], np.uint64)
    v = {2025: rng.integers(-127, 128, size=(8, 64)).astype(np.int8)}
    v[2023], v[2024] = v[2025].copy(), v[2025].copy()
    v[2023][[1, 6]] = rng.integers(-127, 128, size=(2, 64))  # cell 1 differs in 2023 only, 4 in 2024 only, 6 in both
    v[2024][[4, 6]] = rng.integers(-127, 128, size=(2, 64))
    for year in (2023, 2024, 2025):
        d = tmp_path / "index" / f"l40-{year}" / f"b{year}"
        order = rng.permutation(8)  # each year's file order differs, as k-means clusters do
        write_shard(d, "US-RI", [(v[year][order[:4]], ids[order[:4]]), (v[year][order[4:]], ids[order[4:]])])
        (d / "manifest.json").write_text(json.dumps({"build_id": f"b{year}", "k": 2, "regions": ["US-RI"]}))
        np.ones((2, 64), np.float32).tofile(d / "centroids.f32")
    monkeypatch.setattr(layers, "INDEX", tmp_path / "index")
    for name, value in (("INDEX", tmp_path / "index"), ("HIST", tmp_path / "hist"), ("CACHE", tmp_path / "rowidx"),
                        ("KEY", 2025), ("OLD", (2023, 2024)), ("MIN_CELLS", 0), ("FRAC", 1.0)):  # fmt: skip
        monkeypatch.setattr(historystore, name, value)
    historystore.build(0.05, ["US-RI"])
    historystore.add_key(0.05)
    root = matched.build(0.05)
    assert np.load(root / "US-RI.2023.ids.npy").tolist() == sorted(ids[[1, 6]].tolist())
    assert np.load(root / "US-RI.2024.ids.npy").tolist() == sorted(ids[[4, 6]].tolist())

    q = decode(v[2024][4]).astype(np.float32)
    s = {y: decode(v[y]) @ q for y in v}
    kept = {2023: {1, 6}, 2024: {4, 6}}
    kf = {y: np.array([s[y][i] if i in kept[y] else s[2025][i] for i in range(8)]) for y in kept}  # stand-ins
    line = float(np.median(np.concatenate(list(s.values()))))

    def cells(res: dict) -> dict[int, float]:
        return {int(x["site_id"].split(":")[1]): x["change"] for x in res["sites"]}

    def want(sa: np.ndarray, sb: np.ndarray) -> dict[int, float]:
        return {int(ids[i]): float(sb[i] - sa[i]) for i in range(8) if sb[i] >= line and sa[i] < line}

    st = matched.KeyframeStore(root, processes=1)
    try:
        for a, b in ((2023, 2024), (2023, 2025), (2024, 2025)):
            sa = kf[a]
            sb = kf[b] if b in kf else s[2025]
            got = cells(st.change(q, a, b, "gained", line, line, ["US-RI"], [], k_sites=10, merge_m=0))
            assert got.keys() == want(sa, sb).keys()
            assert all(got[c] == pytest.approx(w, abs=1e-5) for c, w in want(sa, sb).items())
        yr = st.year(q, 2023, ["US-RI"], k_sites=8, merge_m=0)
        assert [int(x["site_id"].split(":")[1]) for x in yr["sites"]] == [int(ids[i]) for i in np.argsort(-kf[2023])]
        qk = decode(v[2025][2]).astype(np.float32)  # a different 2025 query: scores the stand-ins, q the kept cells
        yr = st.year(q, 2023, ["US-RI"], k_sites=8, merge_m=0, q_key=qk)
        got_s = {int(x["site_id"].split(":")[1]): x["similarity"] for x in yr["sites"]}
        qn, qkn = q / np.linalg.norm(q), qk / np.linalg.norm(qk)
        for i in range(8):
            w = decode(v[2023][i]) @ qn if i in kept[2023] else decode(v[2025][i]) @ qkn
            assert got_s[int(ids[i])] == pytest.approx(float(w), abs=1e-4)
        assert yr["stats"]["key_query"]
        ex = matched.FullExact(st)
        got = cells(ex.change(q, 2023, 2024, "gained", line, line, ["US-RI"], [], k_sites=10, merge_m=0))
        assert got.keys() == want(s[2023], s[2024]).keys()
        yr = ex.year(q, 2024, ["US-RI"], k_sites=8, merge_m=0)
        assert [int(x["site_id"].split(":")[1]) for x in yr["sites"]] == [int(ids[i]) for i in np.argsort(-s[2024])]
    finally:
        st.close()
