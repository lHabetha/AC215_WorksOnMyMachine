"""/v1/change: the anchor scan with a floor, the id join between layers, and the ranking, against brute force on two
synthetic layers (same cell ids, different vectors), plus the route's validation."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from earthgrep.aef import decode
from earthgrep_search.app import app
from earthgrep_search.change import Condition, RowIndex, change_search, read_rows, region_ids, scores_of
from earthgrep_search.index import Scanner, load_build, plan

TOKEN = {"X-Internal-Token": "test-token"}


def client_for(monkeypatch, index_dir, tmp_path, change="1"):
    monkeypatch.setenv("EARTHGREP_INDEX_DIR", str(index_dir))
    monkeypatch.setenv("EARTHGREP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("EARTHGREP_WORKERS", "1")
    monkeypatch.setenv("SEARCH_INTERNAL_TOKEN", "test-token")
    monkeypatch.setenv("EARTHGREP_CHANGE", change)
    return TestClient(app)


@pytest.fixture
def two_layers(tmp_path, index_writer):
    root = tmp_path / "index"
    b_from = index_writer(root, layer="l40-2018", seed=1)
    b_to = index_writer(root, layer="l40-2024", seed=2)  # the default layer, so the app loads it first
    return root, load_build(b_from, "l40-2018"), load_build(b_to, "l40-2024")


def dense(build, regions=("US-AA", "US-BB")):
    """Every cell of the regions: (ids, decoded vectors, region names), sorted by id."""
    ids, vec, reg = [], [], []
    for name in regions:
        r = build.regions.index(name)
        i = region_ids(build, r)
        ids.append(i)
        vec.append(decode(read_rows(build, r, np.arange(len(i)))))
        reg += [name] * len(i)
    ids = np.concatenate(ids)
    order = np.argsort(ids)
    return ids[order], np.concatenate(vec)[order], np.asarray(reg)[order]


def unit_q(seed=3):
    q = np.random.default_rng(seed).normal(size=64).astype(np.float32)
    return q / np.linalg.norm(q)


def test_read_rows_and_row_index(two_layers, tmp_path):
    _, b, _ = two_layers
    r = b.regions.index("US-AA")
    ids = region_ids(b, r)
    assert len(ids) == 3000
    assert len(np.unique(ids)) == 3000
    idx = RowIndex(tmp_path / "rowidx")
    s_ids, rows = idx.get(b, r)
    assert (np.diff(s_ids.astype(np.int64)) > 0).all()
    np.testing.assert_array_equal(ids[np.asarray(rows)], s_ids)
    assert (tmp_path / "rowidx/l40-2018/test-k16-build/US-AA.ids.npy").is_file()
    again = RowIndex(tmp_path / "rowidx").get(b, r)  # read back from disk
    np.testing.assert_array_equal(again[0], s_ids)


def test_scan_floor_keeps_every_cell_above_it(two_layers):
    _, _, b = two_layers
    ids, vec, _ = dense(b)
    q = unit_q()
    s = vec @ q
    floor = float(np.quantile(s, 0.8))
    p = plan(b, q, b.region_index(["US"]), 1.0, 0)
    ((got_s, got_ids, _),), _ = Scanner(b, 1).run(p, q[None], 10_000, floor=floor)
    assert set(got_ids.tolist()) == set(ids[s >= floor].tolist())
    assert (got_s >= floor).all()


def test_scores_of_joins_by_id(two_layers, tmp_path):
    _, b_from, _ = two_layers
    ids, vec, reg = dense(b_from)
    q = unit_q()
    pick = np.random.default_rng(0).choice(len(ids), 200, replace=False)
    got, found = scores_of(b_from, RowIndex(tmp_path / "ri"), q, ids[pick], reg[pick].tolist())
    assert found.all()
    np.testing.assert_allclose(got, vec[pick] @ q, rtol=1e-6, atol=1e-6)
    missing, found = scores_of(b_from, RowIndex(tmp_path / "ri"), q, np.array([1, 2], np.uint64), ["US-AA", "US-ZZ"])
    assert not found.any()
    assert np.isnan(missing).all()


@pytest.mark.parametrize(("direction", "processes"), [("gained", 1), ("lost", 1), ("gained", 2)])
def test_change_search_equals_brute_force(two_layers, tmp_path, direction, processes):
    _, b_from, b_to = two_layers
    ids, v_from, _ = dense(b_from)
    ids_to, v_to, _ = dense(b_to)
    np.testing.assert_array_equal(ids, ids_to)
    q = unit_q()
    s_from, s_to = v_from @ q, v_to @ q
    line_from, line_to = float(np.quantile(s_from, 0.7)), float(np.quantile(s_to, 0.7))
    if direction == "gained":
        keep = (s_to >= line_to) & (s_from < line_from)
        delta, anchor, other = s_to - s_from, b_to, b_from
    else:
        keep = (s_from >= line_from) & (s_to < line_to)
        delta, anchor, other = s_from - s_to, b_from, b_to
    assert keep.sum() > 50
    scanner = Scanner(anchor, processes)  # 2: the scan and the join run in a process pool
    res = change_search(
        (anchor, scanner),
        other,
        RowIndex(tmp_path / "ri"),
        q,
        ["US"],
        direction=direction,
        line_from=line_from,
        line_to=line_to,
        scan_fraction=1.0,
        min_cells=0,
        max_cells=100_000,
        top_cells=100_000,
    )
    scanner.close()
    assert res.stats["mode"] == "exact"
    assert res.stats["kept"] == keep.sum()
    assert set(res.ids.tolist()) == set(ids[keep].tolist())
    pos = np.searchsorted(ids, res.ids)
    np.testing.assert_allclose(res.change, delta[pos], atol=1e-5)
    np.testing.assert_allclose(res.score_from, s_from[pos], atol=1e-5)
    np.testing.assert_allclose(res.score_to, s_to[pos], atol=1e-5)
    assert (np.diff(res.change) <= 1e-6).all()  # best change first


@pytest.mark.parametrize("processes", [1, 2])
def test_change_search_conditions(two_layers, tmp_path, processes):
    """A condition on the joined year (from) and one on the anchor year (to), against brute force."""
    _, b_from, b_to = two_layers
    ids, v_from, _ = dense(b_from)
    _, v_to, _ = dense(b_to)
    q, c1, c2 = unit_q(3), unit_q(4), unit_q(5)
    s_from, s_to = v_from @ q, v_to @ q
    lf, lt = float(np.quantile(s_from, 0.7)), float(np.quantile(s_to, 0.6))
    m1 = float(np.quantile(v_from @ c1, 0.3))  # "was c1 in from": at least its 30th percentile
    m2 = float(np.quantile(v_to @ c2, 0.8))  # "is not c2 in to": below its 80th percentile
    conds = (Condition(c1, "from", min=m1), Condition(c2, "to", max=m2))
    keep = (s_to >= lt) & (s_from < lf) & (v_from @ c1 >= m1) & (v_to @ c2 < m2)
    assert 20 < keep.sum() < ((s_to >= lt) & (s_from < lf)).sum()
    scanner = Scanner(b_to, processes)
    res = change_search(
        (b_to, scanner),
        b_from,
        RowIndex(tmp_path / "ri"),
        q,
        ["US"],
        direction="gained",
        line_from=lf,
        line_to=lt,
        scan_fraction=1.0,
        min_cells=0,
        max_cells=100_000,
        top_cells=100_000,
        conditions=conds,
    )
    scanner.close()
    assert res.stats["below_line"] == ((s_to >= lt) & (s_from < lf)).sum()
    assert set(res.ids.tolist()) == set(ids[keep].tolist())
    pos = np.searchsorted(ids, res.ids)
    np.testing.assert_allclose(res.conditions[:, 0], (v_from @ c1)[pos], atol=1e-5)
    np.testing.assert_allclose(res.conditions[:, 1], (v_to @ c2)[pos], atol=1e-5)


def change_query(**kw):
    q = unit_q()
    return {
        "vector": q.tolist(),
        "layer_from": "l40-2018",
        "layer_to": "l40-2024",
        "line_from": 0.2,
        "line_to": 0.2,
        "regions": ["US"],
        "k_sites": 10,
    } | kw


def test_v1_change(monkeypatch, tmp_path, two_layers, loaded):
    root, b_from, b_to = two_layers
    ids, v_from, _ = dense(b_from)
    _, v_to, _ = dense(b_to)
    q = unit_q()
    s_from, s_to = v_from @ q, v_to @ q
    lf, lt = float(np.quantile(s_from, 0.7)), float(np.quantile(s_to, 0.7))
    with client_for(monkeypatch, root, tmp_path) as c:
        loaded(c)
        r = c.post("/v1/change", json=change_query(line_from=lf, line_to=lt), headers=TOKEN)
        assert r.status_code == 200, r.text
        body = r.json()
        sites, st = body["sites"], body["stats"]
        assert 1 <= len(sites) <= 10
        changes = [s["change"] for s in sites]
        assert changes == sorted(changes, reverse=True)
        best = np.uint64(sites[0]["site_id"].split(":")[1])  # a Python int would be compared as float64
        i = int(np.searchsorted(ids, best))
        assert ids[i] == best
        assert sites[0]["change"] == pytest.approx(s_to[i] - s_from[i], abs=1e-5)
        assert sites[0]["score_from"] == pytest.approx(s_from[i], abs=1e-5)
        assert s_to[i] >= lt
        assert s_from[i] < lf
        keep = (s_to >= lt) & (s_from < lf)
        assert (st["kept"], st["direction"], st["mode"]) == (int(keep.sum()), "gained", "exact")
        assert st["build_ids"] == ["test-k16-build", "test-k16-build"]

        lost = c.post("/v1/change", json=change_query(direction="lost", line_from=lf, line_to=lt), headers=TOKEN)
        assert lost.status_code == 200, lost.text
        assert lost.json()["stats"]["kept"] == int(((s_from >= lf) & (s_to < lt)).sum())

        c1 = unit_q(4)
        m1 = float(np.quantile(v_from @ c1, 0.5))
        cond = [{"vector": c1.tolist(), "layer": "from", "min": m1}]
        r = c.post("/v1/change", json=change_query(line_from=lf, line_to=lt, conditions=cond), headers=TOKEN)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["stats"]["kept"] == int((keep & (v_from @ c1 >= m1)).sum())
        assert body["stats"]["below_line"] == int(keep.sum())
        assert all(s["conditions"][0] >= m1 - 1e-6 for s in body["sites"])


@pytest.mark.parametrize(
    ("kw", "text"),
    [
        ({"layer_to": "l40-2018"}, "must differ"),
        ({"layer_to": "l320-2024"}, "same resolution"),
        ({"layer_from": "l40-2019"}, "not on local disk"),
        ({"regions": ["US-ZZ"]}, "unknown region"),
        ({"line_to": 2.0}, "less than or equal"),
        ({"conditions": [{"vector": [1.0] * 64, "layer": "from"}]}, "needs min, max or both"),
        ({"conditions": [{"vector": [0.0] * 64, "min": 0.1}]}, "not all zero"),
    ],
)
def test_v1_change_rejects(monkeypatch, tmp_path, two_layers, loaded, kw, text):
    root, _, _ = two_layers
    with client_for(monkeypatch, root, tmp_path) as c:
        loaded(c)
        r = c.post("/v1/change", json=change_query(**kw), headers=TOKEN)
        assert r.status_code == 422
        assert text in r.text
        assert c.post("/v1/change", json=change_query()).status_code == 401


def test_v1_change_off_by_default(monkeypatch, tmp_path, two_layers, loaded):
    root, _, _ = two_layers
    monkeypatch.delenv("EARTHGREP_CHANGE", raising=False)
    with client_for(monkeypatch, root, tmp_path, change="0") as c:
        loaded(c)
        r = c.post("/v1/change", json=change_query(), headers=TOKEN)
        assert r.status_code == 501
        assert "EARTHGREP_CHANGE=1" in r.text
