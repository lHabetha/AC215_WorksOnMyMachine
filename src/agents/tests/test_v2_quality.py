"""Result quality (evals/quality.py): shown places from the events, hold-out of the examples, matching, aggregation."""

import json
import math

import pytest

from earthgrep_agents.v2.evals import quality as q

LAT = 42.0
KX = 111_320 * math.cos(math.radians(LAT))  # metres per degree of longitude at LAT
KY = 110_540


def at(east_m: float, north_m: float = 0.0, lon0: float = -71.0) -> tuple[float, float]:
    """A point east_m / north_m metres from (lon0, LAT)."""
    return lon0 + east_m / KX, LAT + north_m / KY


def square(cx: float, cy: float, half_m: float) -> dict:
    dx, dy = half_m / KX, half_m / KY
    ring = [[cx - dx, cy - dy], [cx + dx, cy - dy], [cx + dx, cy + dy], [cx - dx, cy + dy], [cx - dx, cy - dy]]
    return {"type": "Polygon", "coordinates": [ring]}


def feature(fid: str, geom: dict, small: bool = False) -> dict:
    return {"type": "Feature", "id": fid, "geometry": geom, "properties": {"small": small}}


# Six truth features one kilometre apart along a parallel
C1, C2, C3, C4, C5, C6 = (at(1000 * i) for i in range(6))
TRUTH = [
    feature("W1", square(*C1, 200)),
    feature("W2", square(*C2, 200)),
    feature("N3", {"type": "Point", "coordinates": list(C3)}),
    feature("W4", square(*C4, 100), small=True),
    feature("W5", square(*C5, 200)),  # used as an example (by OSM id)
    feature("W6", square(*C6, 200)),  # a web example sits on it (no OSM id)
]


def item(pid: str, lonlat: tuple[float, float], **extra) -> dict:
    return {"place_id": pid, "rank": 1, "score": 0.9, "lon": lonlat[0], "lat": lonlat[1], "chip_id": f"c-{pid}"} | extra


def events(last_show_ids: list[str]) -> list[dict]:
    p2 = at(1000 + 200 + 120)  # 120 m east of W2's east edge
    p3 = at(2000 + 400)  # 400 m from the point N3
    p5 = at(50_000)  # nowhere
    first_round = [item("p1", C1), item("p2", p2), item("p3", p3), item("p4", C4), item("p5", p5),
                   item("ex1", C5, example=True, ref="way/5")]  # fmt: skip
    labels = {"p1": "sure_yes", "p2": "likely_yes", "p3": "unsure", "p4": "likely_no", "p5": "sure_no"}
    return [
        {"type": "examples", "data": {"search_id": "s", "accepted": 1, "areas": 1, "examples": [
            {"id": "ex1", "ref": "way/5", "lon": C5[0], "lat": C5[1], "accepted": True, "origin": "example"},
            {"id": "ex2", "ref": "https://example.org/x", "lon": C6[0], "lat": C6[1], "accepted": False,
             "origin": "example"}]}},
        {"type": "round", "data": {"search_id": "s", "round_id": "r1", "n": 6, "type": "initial",
                                   "results": first_round}},
        {"type": "show", "data": {"search_id": "s", "round_id": "r1", "filter": "all", "place_ids": ["p1", "p2"]}},
        *[{"type": "check_result", "data": {"search_id": "s", "place_id": pid, "label": lab, "score": 1}}
          for pid, lab in labels.items()],
        {"type": "round", "data": {"search_id": "s", "round_id": "r1", "n": 5, "type": "initial",
                                   "results": [i | {"check_score": 1} for i in first_round[:5]]}},
        {"type": "show", "data": {"search_id": "s", "round_id": "r1", "filter": "default", "place_ids": last_show_ids}},
    ]  # fmt: skip


SPEC = q.TruthSpec("US-MA", ("leisure=golf_course",), min_area_m2=50_000, match_m=150)
SHOWN = ["p1", "p2", "p3", "p4", "p5", "ex1"]


def test_osm_key():
    assert q.osm_key("way/123") == "W123"
    assert q.osm_key("relation/9") == "R9"
    assert q.osm_key("node/4") == "N4"
    assert q.osm_key("Q42") is None
    assert q.osm_key("https://example.org") is None
    assert q.osm_key("result/abc") is None
    assert q.osm_key(None) is None


def test_dist_m_inside_edge_and_point():
    assert q.dist_m(*C1, TRUTH[0]["geometry"]) == 0.0
    assert q.dist_m(*at(1000 + 200 + 120), TRUTH[1]["geometry"]) == pytest.approx(120, abs=2)
    assert q.dist_m(*at(2000 + 400), TRUTH[2]["geometry"]) == pytest.approx(400, abs=2)
    # diagonal from a corner
    assert q.dist_m(*at(200 + 300, 200 + 400), TRUTH[0]["geometry"]) == pytest.approx(500, abs=3)


def test_shown_places_last_show_without_examples():
    shown, examples, unresolved = q.shown_places(events(SHOWN))
    assert [p["place_id"] for p in shown] == ["p1", "p2", "p3", "p4", "p5"]
    assert shown[0]["label"] == "sure_yes"
    assert shown[0]["check_score"] == 1  # the later round's item wins
    assert {ex["id"] for ex in examples} == {"ex1", "ex2"}
    assert unresolved == 0


def test_shown_places_unresolved_and_detail_fallback():
    evs = events([*SHOWN, "p9"])
    assert q.shown_places(evs)[2] == 1
    detail = [
        {"id": "p9", "lon": -70.0, "lat": 41.0, "origin": "result"},
        {"id": "ex3", "lon": 0, "lat": 0, "origin": "example"},
    ]
    shown, examples, unresolved = q.shown_places(evs, detail)
    assert unresolved == 0
    assert shown[-1]["place_id"] == "p9"
    assert shown[-1]["label"] is None
    assert len(examples) == 3


def test_held_out_drops_example_ids_and_nearby_features():
    _, examples, _ = q.shown_places(events(SHOWN))
    held = q.held_out(TRUTH, examples)
    assert [f["id"] for f in held] == ["W1", "W2", "N3", "W4"]


def test_score():
    r = q.score(events(SHOWN), TRUTH, SPEC)
    assert (r.shown, r.hits) == (5, 3)  # p1 in W1, p2 120 m from W2, p4 in the small W4; p3 at 400 m and p5 miss
    assert r.precision == pytest.approx(0.6)
    assert (r.held_out, r.recall) == (3, pytest.approx(2 / 3))  # W1, W2 found; N3 not; W4 is small
    assert r.recall_ceiling == 1.0  # 5 shown against 3 held-out: k did not bind
    assert (r.yes_shown, r.yes_hits, r.precision_yes) == (2, 2, 1.0)
    assert (r.examples, r.examples_accepted, r.rounds, r.unresolved) == (2, 1, 1, 0)
    assert [u["place_id"] for u in r.unmatched] == ["p3", "p5"]
    assert r.unmatched[0]["chip_id"] == "c-p3"
    assert r.unmatched[0]["label"] == "unsure"
    json.dumps(r.row())  # rows go into results.jsonl


def test_score_yes_from_check_score_without_labels():
    evs = [e for e in events(SHOWN) if e["type"] != "check_result"]
    r = q.score(evs, TRUTH, SPEC)
    assert (r.yes_shown, r.yes_hits) == (5, 3)  # the later round gave every item check_score 1
    assert r.precision_yes == pytest.approx(0.6)


def test_score_nothing_shown_or_no_truth():
    r = q.score(events([]), TRUTH, SPEC)
    assert (r.shown, r.precision, r.precision_yes, r.recall, r.recall_ceiling) == (0, None, None, 0.0, 0.0)
    r = q.score(events(SHOWN), [], SPEC)
    assert (r.precision, r.recall, r.held_out, r.recall_ceiling) == (0.0, None, 0, None)


def test_truth_round_trip_and_version(tmp_path):
    path = tmp_path / "golf_ma.geojson.gz"
    sha = q.write_truth(path, TRUTH)
    assert len(sha) == 64
    assert q.load_truth(path) == TRUTH
    assert q.write_truth(tmp_path / "again.geojson.gz", TRUTH) == sha  # content-addressed: no name, no timestamp
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"golf_ma": {"sha256": sha}}))
    assert len(q.truth_version(manifest)) == 10


def test_aggregate():
    rows = [
        {"name": "golf", "precision": 0.5, "recall": 0.2, "precision_yes": None, "shown": 10, "recall_ceiling": 0.5},
        {"name": "golf", "precision": 1.0, "recall": 0.4, "precision_yes": 1.0, "shown": 20, "recall_ceiling": 1.0},
        {"name": "solar", "precision": None, "recall": 0.2, "precision_yes": None, "shown": 0},
        {"name": "rules_only", "pass": True},
    ]
    a = q.aggregate(rows)
    assert a["n_queries"] == 2
    assert set(a["queries"]) == {"golf", "solar"}
    assert a["queries"]["golf"]["precision"] == {"mean": 0.75, "min": 0.5, "max": 1.0}
    assert a["queries"]["golf"]["repeats"] == 2
    assert a["queries"]["golf"]["shown"] == 15
    assert a["queries"]["solar"]["precision"] is None
    assert a["macro_precision"] == 0.75
    assert a["macro_recall"] == pytest.approx((0.3 + 0.2) / 2)
    assert a["macro_precision_yes"] == 1.0
    assert a["queries"]["golf"]["recall_ceiling"]["mean"] == 0.75
    assert a["macro_recall_ceiling"] == 0.75  # solar has none
    assert q.aggregate([])["macro_precision"] is None
