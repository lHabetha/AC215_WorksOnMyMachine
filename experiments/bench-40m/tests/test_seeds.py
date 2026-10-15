import numpy as np
import pytest
from pyproj import Transformer

from bench40m.seeds import make_queries, pick_largest, query_vectors
from earthgrep.layers import list_tiles
from earthgrep.testing import make_layer
from earthgrep_index.layerview import LayerView


def _seed(seed_id, concept, rarity, lat, lon):
    return {
        "seed_id": seed_id,
        "concept": concept,
        "rarity": rarity,
        "lat": lat,
        "lon": lon,
        "source": "t",
        "osm": None,
    }


def _cell_latlon(layer_dir, tile_no, offset):
    meta = list_tiles(layer_dir)[tile_no]
    x, y = meta.cell_xy(np.array([offset]))
    lon, lat = Transformer.from_crs(meta.epsg, 4326, always_xy=True).transform(x[0], y[0])
    return lat, lon


def test_pick_largest_filters_by_area_and_breaks_ties_by_id():
    cands = [
        {"osm": "way/3", "ha": 5.0},
        {"osm": "way/1", "ha": 5.0},
        {"osm": "way/2", "ha": 0.5},
        {"osm": "way/4", "ha": 9},
    ]
    assert [c["osm"] for c in pick_largest(cands, n=2, min_ha=1.0)] == ["way/4", "way/1"]


def test_make_queries_mean_two_cells_and_leave_one_out_for_rare():
    seeds = [_seed(f"q{i}", "quarry", "rare", 0, 0) for i in range(4)] + [
        _seed(f"f{i}", "forest", "common", 0, 0) for i in range(3)
    ]
    qs = make_queries(seeds)
    kinds = [(q["concept"], q["kind"], tuple(q["seed_ids"])) for q in qs]
    assert ("quarry", "mean", ("q0", "q1", "q2", "q3")) in kinds
    assert ("quarry", "cell", ("q0",)) in kinds
    assert ("quarry", "cell", ("q1",)) in kinds
    assert ("quarry", "mean_loo", ("q1", "q2", "q3")) in kinds
    assert not [k for k in kinds if k[0] == "forest" and k[1] == "mean_loo"]
    assert len(qs) == 4 + 3
    assert len({q["query_id"] for q in qs}) == len(qs)


def test_query_vectors_mean_is_unit_and_cell_matches_layer(tmp_path):
    make_layer(tmp_path, level_m=40, size=8, masked_frac=0.0)
    layer = LayerView(tmp_path)
    a, b = _cell_latlon(tmp_path, 0, 9), _cell_latlon(tmp_path, 0, 20)
    seeds = {
        "seeds": [_seed("s0", "x", "rare", *a), _seed("s1", "x", "rare", *b)],
        "queries": [
            {"query_id": "x-mean", "kind": "mean", "seed_ids": ["s0", "s1"]},
            {"query_id": "x-cell-0", "kind": "cell", "seed_ids": ["s0"]},
        ],
    }
    ids, q = query_vectors(seeds, layer)
    assert ids == ["x-mean", "x-cell-0"]
    np.testing.assert_allclose(np.linalg.norm(q, axis=1), 1, atol=1e-6)
    v = layer.vectors(0)[9].astype(np.float64)
    expect = v * np.abs(v) / np.linalg.norm(v * np.abs(v))
    np.testing.assert_allclose(q[1], expect, atol=1e-6)


def test_masked_seed_raises_with_seed_id(tmp_path):
    make_layer(tmp_path, level_m=40, size=8, masked_frac=0.0)
    layer = LayerView(tmp_path)
    layer.vectors(0)  # memmap is read-only; mask a cell on disk instead
    npy = tmp_path / "10N" / "synthetic-0.npy"
    arr = np.load(npy, mmap_mode="r+")
    arr.reshape(-1, 64)[9] = -128
    arr.flush()
    lat, lon = _cell_latlon(tmp_path, 0, 9)
    seeds = {
        "seeds": [_seed("bad-seed", "x", "rare", lat, lon)],
        "queries": [{"query_id": "q", "kind": "cell", "seed_ids": ["bad-seed"]}],
    }
    with pytest.raises(ValueError, match="bad-seed"):
        query_vectors(seeds, LayerView(tmp_path))


def test_seed_outside_layer_raises_with_seed_id(tmp_path):
    make_layer(tmp_path, level_m=40, size=8)
    seeds = {
        "seeds": [_seed("far-away", "x", "rare", 47.0, 8.0)],
        "queries": [{"query_id": "q", "kind": "cell", "seed_ids": ["far-away"]}],
    }
    with pytest.raises(ValueError, match="far-away"):
        query_vectors(seeds, LayerView(tmp_path))


def test_overpass_sends_a_descriptive_user_agent(tmp_path, monkeypatch):
    # overpass-api.de answers 406 to the default python-requests agent (measured 14 Oct 2026)
    import bench40m.seeds as seeds

    sent = {}

    class Reply:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"elements": []}

    def post(url, data, headers, timeout):
        sent["ua"] = headers["User-Agent"]
        return Reply()

    monkeypatch.setattr(seeds.requests, "post", post)
    monkeypatch.setattr(seeds.time, "sleep", lambda s: None)
    seeds.overpass("[out:json];node(1);out;", tmp_path)
    assert sent["ua"].startswith("earthgrep-")


def test_overpass_rotates_servers_on_504_and_logs(tmp_path, monkeypatch, capsys):
    import bench40m.seeds as seeds

    urls = []

    class Reply:
        def __init__(self, code):
            self.status_code = code

        def raise_for_status(self):
            pass

        def json(self):
            return {"elements": [1]}

    def post(url, data, headers, timeout):
        urls.append(url)
        return Reply(504 if len(urls) < 3 else 200)

    monkeypatch.setattr(seeds.requests, "post", post)
    monkeypatch.setattr(seeds.time, "sleep", lambda s: None)
    assert seeds.overpass("[out:json];way(1);out;", tmp_path)["elements"] == [1]
    assert urls == seeds.OVERPASS_SERVERS[:3]
    assert capsys.readouterr().err.count('"overpass retry"') == 2


def _fake_overpass(monkeypatch, replies):
    """replies: list of (status, json) returned in order; returns the list of URLs posted to."""
    import bench40m.seeds as seeds

    urls = []

    class Reply:
        def __init__(self, code, body):
            self.status_code, self.body = code, body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

    def post(url, data, headers, timeout):
        urls.append(url)
        return Reply(*replies[len(urls) - 1])

    monkeypatch.setattr(seeds.requests, "post", post)
    monkeypatch.setattr(seeds.time, "sleep", lambda s: None)
    return urls


def test_geometry_is_fetched_from_the_server_that_answered_the_candidates(tmp_path, monkeypatch):
    import bench40m.seeds as seeds

    ring = [
        {"lon": -96.0, "lat": 31.0},
        {"lon": -95.9, "lat": 31.0},
        {"lon": -95.9, "lat": 31.1},
        {"lon": -96.0, "lat": 31.0},
    ]
    cand = {
        "osm3s": {"timestamp_osm_base": "2026-10-14T20:00:00Z"},
        "elements": [
            {
                "id": 7,
                "tags": {"name": "Q"},
                "bounds": {"minlat": 31.0, "minlon": -96.0, "maxlat": 31.1, "maxlon": -95.9},
            }
        ],
    }
    geo = {"osm3s": {"timestamp_osm_base": "2026-07-28T00:00:00Z"}, "elements": [{"geometry": ring}]}
    urls = _fake_overpass(monkeypatch, [(504, {}), (200, cand), (200, geo)])
    seed = seeds._osm_seed("quarry", "texas", tmp_path)
    assert urls == [seeds.OVERPASS_SERVERS[0], seeds.OVERPASS_SERVERS[1], seeds.OVERPASS_SERVERS[1]]
    assert seed["osm_server"] == seeds.OVERPASS_SERVERS[1]
    assert seed["osm_base"] == "2026-07-28T00:00:00Z"  # the snapshot the point was computed from
    assert seed["osm_base_candidates"] == "2026-10-14T20:00:00Z"


def test_empty_required_answer_raises_and_is_not_cached(tmp_path, monkeypatch):
    import bench40m.seeds as seeds

    _fake_overpass(monkeypatch, [(200, {"elements": []})])
    with pytest.raises(ValueError, match="no elements"):
        seeds.overpass("[out:json];way(9);out geom;", tmp_path, require_elements=True)
    assert not list((tmp_path / "overpass").glob("*.json")) if (tmp_path / "overpass").exists() else True


def test_polygon_ha_of_a_one_km_square_at_the_equator():
    from bench40m.seeds import polygon_ha

    d = 1 / 111.32  # ~1 km of latitude / longitude at the equator
    ring = [(0, 0), (d, 0), (d, d), (0, d), (0, 0)]
    assert 99 < polygon_ha(ring) < 101


def test_osm_seed_skips_a_candidate_whose_polygon_is_too_small(tmp_path, monkeypatch):
    import bench40m.seeds as seeds

    big_bbox = {"minlat": 31.0, "minlon": -96.0, "maxlat": 31.1, "maxlon": -95.9}  # ~10 km x 10 km box
    sliver = [
        {"lon": -96.0, "lat": 31.0},
        {"lon": -95.9, "lat": 31.1},
        {"lon": -95.9, "lat": 31.10001},
        {"lon": -96.0, "lat": 31.0},
    ]  # thin diagonal: almost no area
    square = [
        {"lon": -96.0, "lat": 31.0},
        {"lon": -95.99, "lat": 31.0},
        {"lon": -95.99, "lat": 31.01},
        {"lon": -96.0, "lat": 31.01},
        {"lon": -96.0, "lat": 31.0},
    ]  # ~1 km^2 = ~100 ha
    small_bbox = {"minlat": 31.0, "minlon": -96.0, "maxlat": 31.01, "maxlon": -95.99}
    base = {"timestamp_osm_base": "2026-10-14T20:00:00Z"}
    cand = {
        "osm3s": base,
        "elements": [{"id": 1, "tags": {}, "bounds": big_bbox}, {"id": 2, "tags": {}, "bounds": small_bbox}],
    }
    _fake_overpass(
        monkeypatch,
        [
            (200, cand),
            (200, {"osm3s": base, "elements": [{"geometry": sliver}]}),
            (200, {"osm3s": base, "elements": [{"geometry": square}]}),
        ],
    )
    seed = seeds._osm_seed("quarry", "texas", tmp_path)
    assert seed["osm"] == "way/2"
    assert 90 < seed["area_ha"] < 110
    assert seed["osm_base"] == seed["osm_base_candidates"] == "2026-10-14T20:00:00Z"


def test_overpass_runtime_error_remark_raises_and_is_not_cached(tmp_path, monkeypatch):
    import bench40m.seeds as seeds

    _fake_overpass(monkeypatch, [(200, {"elements": [{"id": 1}], "remark": "runtime error: Query timed out"})])
    with pytest.raises(ValueError, match="runtime error"):
        seeds.overpass("[out:json];way(5);out;", tmp_path)
    assert not (tmp_path / "overpass").exists() or not list((tmp_path / "overpass").glob("*.json"))


def test_common_concept_widens_the_sub_box_until_a_polygon_qualifies(tmp_path, monkeypatch):
    import bench40m.seeds as seeds

    base = {"timestamp_osm_base": "2026-10-14T20:00:00Z"}
    square = [
        {"lon": -96.0, "lat": 31.0},
        {"lon": -95.99, "lat": 31.0},
        {"lon": -95.99, "lat": 31.01},
        {"lon": -96.0, "lat": 31.01},
        {"lon": -96.0, "lat": 31.0},
    ]
    bbox = {"minlat": 31.0, "minlon": -96.0, "maxlat": 31.01, "maxlon": -95.99}
    _fake_overpass(
        monkeypatch,
        [
            (200, {"osm3s": base, "elements": []}),
            (200, {"osm3s": base, "elements": [{"id": 3, "tags": {}, "bounds": bbox}]}),
            (200, {"osm3s": base, "elements": [{"geometry": square}]}),
        ],
    )
    seed = seeds._osm_seed("forest", "texas", tmp_path)
    assert seed["osm"] == "way/3"
    assert "1.0 deg sub-box" in seed["source"]


def test_confirmed_queries_use_only_ok_seeds_and_merge_duplicates():
    from bench40m.seeds import confirmed_query_set

    seeds = [_seed(f"q{i}", "quarry", "rare", 0, 0) for i in range(4)] + [
        _seed(f"s{i}", "solar", "rare", 0, 0) for i in range(3)
    ]
    checks = {
        "q0": {"status": "off_target"},
        "q1": {"status": "ok"},
        "q2": {"status": "unclear"},
        "q3": {"status": "off_target"},
        "s0": {"status": "ok"},
        "s1": {"status": "ok"},
        "s2": {"status": "ok"},
    }
    qs = confirmed_query_set(seeds, checks)
    by = {(q["concept"], q["kind"], tuple(q["seed_ids"])): q["sets"] for q in qs}
    # quarry: one ok seed -> a single cell query only (no mean of one, no leave-one-out)
    assert by[("quarry", "cell", ("q1",))] == ["all", "confirmed"]  # q1 is also the all-seeds cell-1 query
    assert not [k for k in by if k[0] == "quarry" and k[1] in ("mean", "mean_loo") and "confirmed" in by[k]]
    assert by[("quarry", "mean", ("q0", "q1", "q2", "q3"))] == ["all"]
    # solar: all ok -> the confirmed queries are the all-seeds queries, listed once with both sets
    assert by[("solar", "mean", ("s0", "s1", "s2"))] == ["all", "confirmed"]
    assert by[("solar", "mean_loo", ("s1", "s2"))] == ["all", "confirmed"]
    assert len({q["query_id"] for q in qs}) == len(qs)
