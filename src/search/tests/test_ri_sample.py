"""Tests on the Rhode Island sample index (k = 256, 1,785,994 cells; `make sample`). Skipped when it is missing."""

import os
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from earthgrep.aef import DIM, decode
from earthgrep_search.index import Scanner, load_build, plan
from earthgrep_search.sites import cell_centres


@pytest.fixture(scope="module")
def ri(ri_build):
    b = load_build(ri_build, "l40-2024")
    sc = Scanner(b, 2)
    yield b, sc
    sc.close()


def random_cells(build, n, seed):
    """n random (int8 vector, cell id) of the build's first region, uniform over cells."""
    raw = np.memmap(build.path / f"{build.regions[0]}.bin", dtype=np.uint8, mode="r")
    cum = np.cumsum(build.counts[0])
    out_v, out_i = [], []
    for r in np.random.default_rng(seed).choice(int(cum[-1]), n, replace=False):
        c = int(np.searchsorted(cum, r, side="right"))
        j = int(r - (cum[c - 1] if c else 0))
        off, cnt = int(build.offsets[0, c]), int(build.counts[0, c])
        out_v.append(np.array(raw[off + j * DIM : off + (j + 1) * DIM]).view(np.int8))
        out_i.append(raw[off + cnt * DIM + j * 8 : off + cnt * DIM + (j + 1) * 8].view("<u8")[0])
    return np.array(out_v), np.array(out_i, dtype=np.uint64)


def test_ri_build(ri):
    b, _ = ri
    assert b.regions == ("US-RI",)
    assert b.cells == 1_785_994
    assert b.k == 256


def test_ri_recall_at_the_serving_rule(ri):
    """recall@100 of the planned scan (max(0.4 %, 655,360) cells) vs the exact scan, 10 random-cell queries."""
    b, sc = ri
    vecs, _ = random_cells(b, 10, seed=7)
    Q = decode(vecs)
    exact, _ = sc.run(plan(b, Q[0], [0], 1.0, 0), Q, top=100)
    recalls = []
    for qi in range(len(Q)):
        p = plan(b, Q[qi], [0], 0.004, 655_360)
        assert not p.exact
        assert p.cells >= 655_360
        ((_, ids, _),), _ = sc.run(p, Q[qi : qi + 1], top=100)
        recalls.append(len(set(ids.tolist()) & set(exact[qi][1].tolist())) / 100)
    assert np.mean(recalls) >= 0.95, recalls


def test_ri_self_query_finds_the_cell(ri):
    b, sc = ri
    vecs, ids = random_cells(b, 3, seed=3)
    for v, cid in zip(vecs, ids, strict=True):
        q = decode(v[None])[0]
        ((s, got, _),), _ = sc.run(plan(b, q, [0], 0.004, 655_360), q[None], top=50)
        assert cid in got.tolist()
        assert s[0] > 0.9999


def test_ri_app_search(ri_build, monkeypatch, tmp_path, loaded):
    monkeypatch.setenv("EARTHGREP_INDEX_DIR", str(ri_build.parent.parent))
    monkeypatch.setenv("EARTHGREP_INDEX_BUILD", ri_build.name)
    monkeypatch.setenv("EARTHGREP_WORKERS", "2")
    monkeypatch.setenv("EARTHGREP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SEARCH_INTERNAL_TOKEN", "t")
    from earthgrep_search.app import app

    b = load_build(ri_build, "l40-2024")
    vecs, ids = random_cells(b, 1, seed=11)
    lon, lat, _ = cell_centres(ids)
    with TestClient(app) as c:
        loaded(c, timeout=60)
        body = {"vector": decode(vecs)[0].tolist(), "regions": ["US-RI"], "k_sites": 20}
        r = c.post("/v1/search", json=body, headers={"X-Internal-Token": "t"}).json()
        assert r["stats"]["mode"] == "clusters"
        assert r["stats"]["cells_scanned"] >= 655_360
        assert len(r["sites"]) == 20
        top = r["sites"][0]
        assert top["similarity"] > 0.9999
        assert top["region"] == "US-RI"
        excl = c.post("/v1/search", json=body | {"exclude": [[lon[0], lat[0]]]}, headers={"X-Internal-Token": "t"})
        assert all(s["site_id"] != top["site_id"] for s in excl.json()["sites"])


@pytest.mark.network
def test_ri_vectors_equal_the_index(ri, tmp_path):
    """/v1/vectors at a cell centre returns exactly the decoded vector the index stores for that cell (reads the
    cell from Google's public COGs; the first run downloads the 75 MB tile index into tmp_path)."""
    from earthgrep_search.vectors import VectorReader

    b, _ = ri
    vecs, ids = random_cells(b, 12, seed=5)
    lon, lat, _ = cell_centres(ids)
    vr = VectorReader(Path(os.environ.get("EARTHGREP_TEST_CACHE", tmp_path)), disk_gb=1)
    items = vr.vectors(
        [{"id": i, "lon": float(a), "lat": float(o)} for i, (a, o) in enumerate(zip(lon, lat, strict=True))], [], 25
    )
    got = np.array([it["vector"] for it in items], dtype=np.float32)
    assert np.array_equal(got, decode(vecs))


def test_ri_v2_scan_rule_scans_ri_in_full_and_matches_the_exact_scan(ri):
    """P16: RI (1.8 M cells) < n = 6 M, so the base rule scans every cell; the v2 scan equals the MS2 exact scan."""
    from earthgrep.search_v2 import ScanRule
    from earthgrep_search import scanv2

    b, sc = ri
    q = decode(random_cells(b, 1, seed=11)[0])[0]
    scope = scanv2.region_scope(b, [0])
    cells = scanv2.budget(ScanRule.base, scope.cells, 6_000_000, 0.004, 0)
    res = scanv2.find_sites(b, sc, scope, q, cells=cells, k_sites=500, top=100_000, return_cells=True)
    assert res.plan.exact
    assert res.stats["cells_scanned"] == b.cells
    ((_s, ids, _),), _ = sc.run(plan(b, q, [0], 1.0, 0), q[None], top=1000)
    assert np.array_equal(res.best[1][:1000], ids)
    assert len(res.sites) == 500
    assert all(1 <= len(x["cells"]) <= 10 for x in res.sites)


def test_ri_scope_mask_providence(ri, tmp_path):
    """P20/P21: a box around Providence becomes a mask; the masked scan reads it in full and stays inside it."""
    from shapely.geometry import box, mapping

    from earthgrep_search import scanv2, scopes

    b, sc = ri
    g = box(-71.45, 41.78, -71.38, 41.85)
    store = scopes.ScopeStore(tmp_path, 10**9, 10**10)
    info = store.create(b, mapping(g), "providence")
    assert 20_000 < info["cells"] < 40_000
    assert info["regions"] == ["US-RI"]
    got = store.get(b, info["scope_id"])
    assert got is not None
    scope = got[1]
    q = decode(random_cells(b, 1, seed=5)[0])[0]
    res = scanv2.find_sites(b, sc, scope, q, cells=6_000_000, k_sites=100, top=20_000, return_cells=True)
    assert res.stats["cells_scanned"] == info["cells"]
    assert scopes.inside(res.best[1], g, 40).all()


def test_ri_scope_grid_reads_only_near_blocks(ri, tmp_path):
    """The block grid: a few small parks read ~2 % of RI and give exactly the cells a full read gives."""
    from shapely.geometry import MultiPolygon, box

    from earthgrep_search import scopegrid, scopes

    b, _ = ri
    scopegrid.build_grid(b, 0, tmp_path)
    grid = scopegrid.load_grid(tmp_path, "US-RI")
    assert grid is not None
    parks = MultiPolygon([box(-71.45, 41.78, -71.44, 41.79), box(-71.6, 41.5, -71.58, 41.52)])
    cand = scopegrid.candidate_rows(grid, parks, 40)
    assert len(cand) < 0.03 * b.cells
    got = cand[scopes.inside(scopegrid.ids_at(b, 0, cand), parks, 40)]
    full = np.flatnonzero(scopes.inside(np.concatenate(list(scopes.region_ids(b, 0))), parks, 40))
    assert len(full) > 1000
    assert np.array_equal(got, full)
