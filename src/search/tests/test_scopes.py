import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer
from shapely.geometry import Polygon, mapping

from earthgrep.aef import decode
from earthgrep.grid import E0
from earthgrep_search import scanv2, scopes
from earthgrep_search.app import app
from earthgrep_search.index import Scanner, load_build, resolve_build_dir
from earthgrep_search.sites import unpack_ids

ROW0 = 4_505_600 // 40  # first row of the synthetic index (tests/conftest.py write_index)


def utm_box(r0, r1, c0, c1, zone=19):
    """GeoJSON polygon over cells rows r0..r1-1, cols c0..c1-1 of the zone's 40 m grid (edges on cell edges)."""
    t = Transformer.from_crs(32600 + zone, 4326, always_xy=True)
    xs = [E0 + c * 40 for c in (c0, c1, c1, c0)]
    ys = [r * 40 for r in (r0, r0, r1, r1)]
    return mapping(Polygon(list(zip(*t.transform(xs, ys), strict=True))))


BOX = utm_box(ROW0 + 5, ROW0 + 15, 6420, 6440)  # 10 x 20 cells of US-AA


@pytest.fixture
def build(synthetic_index):
    return load_build(resolve_build_dir(synthetic_index, "l40-2024"), "l40-2024")


@pytest.fixture
def client(monkeypatch, synthetic_index, tmp_path, loaded):
    env = {"EARTHGREP_INDEX_DIR": synthetic_index, "EARTHGREP_CACHE_DIR": tmp_path / "c", "EARTHGREP_SCOPES": 1}
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.setenv("EARTHGREP_ALLOW_NO_TOKEN", "1")
    monkeypatch.setenv("EARTHGREP_WORKERS", "1")
    with TestClient(app) as c:
        loaded(c)
        yield c


def in_box(ids):
    u = unpack_ids(np.asarray(ids, np.uint64))
    return ((u["row"] >= ROW0 + 5) & (u["row"] < ROW0 + 15) & (u["col"] >= 6420) & (u["col"] < 6440)).all()


def test_create_and_get_scope(build, tmp_path):
    store = scopes.ScopeStore(tmp_path / "s", 10**9, 10**9)
    info = store.create(build, BOX, "box")
    assert info["cells"] == 200
    assert info["regions"] == ["US-AA"]
    assert 0.95 < info["coverage"] <= 1
    assert info["area_km2"] == pytest.approx(0.32, rel=0.02)
    assert store.create(build, BOX, "again")["scope_id"] == info["scope_id"]  # idempotent
    got = store.get(build, info["scope_id"])
    assert got is not None
    scope = got[1]
    assert scope.cells == 200
    assert scope.regions == [0]
    assert store.get(build, "sc-nope") is None
    assert f"{build.layer}/{build.build_id}" in store.quick  # quick extents until warm() has run
    store.warm(build)
    assert (tmp_path / "s" / "l40-2024" / "bounds-test-k16-build.json").is_file()
    assert store.create(build, BOX, None)["cells"] == 200
    assert scopes.ScopeStore(tmp_path / "s", 10**9, 10**9).get(build, info["scope_id"]) is not None  # from disk
    far = store.create(build, utm_box(ROW0 + 1000, ROW0 + 1010, 6420, 6440), None)
    assert far["cells"] == 0
    assert far["regions"] == []
    with pytest.raises(scopes.ScopeTooBig):
        scopes.ScopeStore(tmp_path / "t", 100, 10**9).create(build, BOX, None)


def test_raster_and_point_tests_agree(build, monkeypatch):
    ring = list(utm_box(ROW0, ROW0 + 30, 6400, 6500)["coordinates"][0])
    tri = Polygon([*ring[:3], ring[0]])  # a triangle: a slanted edge through the cells
    ids = np.concatenate(list(scopes.region_ids(build, 0)))
    a = scopes.inside(ids, tri, 40)
    monkeypatch.setattr(scopes, "RASTER_MAX_PX", 0)
    b = scopes.inside(ids, tri, 40)
    assert 1000 < a.sum() < 2000
    assert (a != b).sum() <= 2  # centres exactly on the edge may differ


@pytest.mark.parametrize("processes", [1, 2])
def test_masked_scan_matches_brute_force(build, tmp_path, processes):
    info = scopes.ScopeStore(tmp_path, 10**9, 10**9).create(build, BOX, None)
    got = scopes.ScopeStore(tmp_path, 10**9, 10**9).get(build, info["scope_id"])
    assert got is not None
    scope = got[1]
    words = np.fromfile(build.path / "US-AA.bin", np.uint8)
    assert scope.mask_dir is not None
    rows = np.fromfile(scope.mask_dir / "US-AA.rows", "<u4")
    ids = np.concatenate(list(scopes.region_ids(build, 0)))[rows]
    cl = np.searchsorted(build.offsets[0] // 72, rows, side="right") - 1
    off = build.offsets[0, cl] + (rows - build.offsets[0, cl] // 72) * 64
    vec = words[off[:, None] + np.arange(64)].view(np.int8)
    q = decode(vec[:1])[0]
    sc = Scanner(build, processes, chunk_rows=50)
    try:
        res = scanv2.find_sites(build, sc, scope, q, cells=200, k_sites=500, top=100, merge_m=0)
    finally:
        sc.close()
    s = decode(vec) @ q
    order = np.lexsort((ids, -s))[:100]
    assert np.array_equal(res.best[1], ids[order])
    assert res.stats["cells_in_scope"] == 200


def test_routes(client):
    assert client.post("/v1/scopes", json={"geometry": {"type": "Point", "coordinates": [0, 0]}}).status_code == 422
    info = client.post("/v1/scopes", json={"geometry": BOX, "name": "box"}).json()
    assert info["cells"] == 200
    assert client.get(f"/v1/scopes/{info['scope_id']}").json() == info
    assert client.get("/v1/scopes/sc-nope").status_code == 404
    body = {"vector": [0.1] * 64, "scope_id": info["scope_id"], "scan_rule": "base", "return_cells": True}
    r = client.post("/v1/search", json=body | {"merge_m": 0, "k_sites": 500}).json()
    assert r["stats"]["cells_in_scope"] == r["stats"]["cells_scanned"] == 200
    assert r["stats"]["scope_id"] == info["scope_id"]
    assert len(r["sites"]) == 200
    assert in_box([c["cell_id"] for s in r["sites"] for c in s["cells"]])
    smp = client.post("/v1/sample", json={"scope_id": info["scope_id"], "n": 50, "seed": 2}).json()
    assert len(smp["cells"]) == 50
    assert smp["cells_in_scope"] == 200
    assert in_box([c["cell_id"] for c in smp["cells"]])
    assert client.post("/v1/search", json=body | {"scope_id": "sc-nope"}).status_code == 422


def test_scopes_off_by_default(monkeypatch, synthetic_index, tmp_path, loaded):
    monkeypatch.setenv("EARTHGREP_INDEX_DIR", str(synthetic_index))
    monkeypatch.setenv("EARTHGREP_ALLOW_NO_TOKEN", "1")
    monkeypatch.setenv("EARTHGREP_WORKERS", "1")
    with TestClient(app) as c:
        loaded(c)
        assert c.post("/v1/scopes", json={"geometry": BOX}).status_code == 501
        assert c.post("/v1/search", json={"vector": [0.1] * 64, "scope_id": "sc-x"}).status_code == 501


def test_quick_extent_contains_the_exact_one(build, monkeypatch):
    monkeypatch.setattr(scopes, "QUICK_PER_CLUSTER", 2)
    for r in (0, 1):
        (exact,) = scopes.region_bounds(build, r)
        (quick,) = scopes.region_bounds(build, r, quick=True)
        assert quick[:2] == exact[:2]
        assert quick[2] <= exact[2]
        assert quick[3] >= exact[3]
        assert quick[4] <= exact[4]
        assert quick[5] >= exact[5]


def test_grid_is_a_block_sorted_permutation(build, tmp_path):
    from earthgrep_search import scopegrid

    scopegrid.build_grid(build, 0, tmp_path)
    grid = scopegrid.load_grid(tmp_path, "US-AA")
    assert grid is not None
    lay, off, perm = grid
    assert np.array_equal(np.sort(perm), np.arange(3000))
    ids = np.concatenate(list(scopes.region_ids(build, 0)))
    blk = lay.block_of(ids[perm])
    assert np.array_equal(blk, np.sort(blk))  # grouped by block
    for b in range(lay.blocks):
        assert (blk[off[b] : off[b + 1]] == b).all()
        assert (np.diff(perm[off[b] : off[b + 1]].astype(int)) > 0).all()
    cand = scopegrid.candidate_rows((lay, off, perm), Polygon(BOX["coordinates"][0]), 40)
    assert set(np.flatnonzero(scopes.inside(ids, Polygon(BOX["coordinates"][0]), 40))) <= set(cand.tolist())
    assert np.array_equal(scopegrid.ids_at(build, 0, cand), ids[cand])


def test_region_ids_streams_in_bounded_chunks(build):
    """region_ids is a generator (a remote mask on Texas must not hold the region's ids at once), its chunks are
    about `chunk` ids (at most one cluster more), and together they are every id in row order."""
    import types

    from earthgrep_search import scopegrid

    n = int(build.counts[0].sum())
    want = scopegrid.ids_at(build, 0, np.arange(n))
    gen = scopegrid.region_ids(build, 0, chunk=500)
    assert isinstance(gen, types.GeneratorType)
    chunks = list(gen)
    assert len(chunks) > 3
    assert max(len(c) for c in chunks) <= 500 + int(build.counts[0].max())
    np.testing.assert_array_equal(np.concatenate(chunks), want)
    np.testing.assert_array_equal(np.concatenate(list(scopegrid.region_ids(build, 0))), want)  # one big chunk


def test_clean_stale_keeps_this_process_temp_files(tmp_path):
    import os
    import time

    from earthgrep_search import scopegrid

    old, new, done = tmp_path / ".US-AA.1.perm", tmp_path / ".US-AA.2.npz", tmp_path / "US-AA.perm"
    for f in (old, new, done):
        f.write_bytes(b"x")
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    os.utime(done, (time.time() - 3600, time.time() - 3600))
    assert scopegrid.clean_stale(tmp_path) == [old]
    assert new.exists()
    assert done.exists()
    assert scopegrid.clean_stale(tmp_path / "missing") == []


def test_multipart_polygon_and_read_limit(build, tmp_path):
    a = BOX["coordinates"]
    b = utm_box(ROW0 + 201, ROW0 + 205, 6410, 6415)["coordinates"]  # 4 x 5 cells of US-BB
    multi = {"type": "MultiPolygon", "coordinates": [a, b]}
    with pytest.raises(scopes.ScopeTooBig, match="still being built"):
        scopes.ScopeStore(tmp_path, 10**9, 100).create(build, multi, None)
    store = scopes.ScopeStore(tmp_path, 10**9, 10**9)
    (tmp_path / "l40-2024" / "grid-old-build").mkdir(parents=True)
    store.warm(build)
    assert not (tmp_path / "l40-2024" / "grid-old-build").exists()
    info = scopes.ScopeStore(tmp_path, 10**9, 4000).create(build, multi, None)  # grids built: reads only near blocks
    assert info["cells"] == 220
    assert info["regions"] == ["US-AA", "US-BB"]


def test_warm_builds_grids_when_an_old_bounds_file_exists(build, tmp_path):
    """Upgrade path: a bounds file from before the grids (or an interrupted run) must not stop warm()."""
    store = scopes.ScopeStore(tmp_path, 10**9, 10**9)
    store._path(build).parent.mkdir(parents=True)
    store._path(build).write_text('{"US-AA": [], "US-BB": []}')  # what the pre-grid code left behind
    store.warm(build)
    grid = store.grid_dir(build)
    assert (grid / "DONE").is_file()
    assert (grid / "US-AA.perm").is_file()
    assert (grid / "US-BB.perm").is_file()
    assert json.loads(store._path(build).read_text())["US-AA"]  # exact extents rewritten from the grids
    (grid / "US-BB.perm").unlink()  # DONE written last: a finished run is not redone
    scopes.ScopeStore(tmp_path, 10**9, 10**9).warm(build)
    assert not (grid / "US-BB.perm").exists()
