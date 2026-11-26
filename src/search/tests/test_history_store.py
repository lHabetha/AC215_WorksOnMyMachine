"""Change queries over the change store (earthgrep_search.history.store) against brute force over the same store
files, on a store built from synthetic 9-year layers; plus /v1/change answering from the store."""

import json
import os
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer
from shapely.geometry import Polygon, mapping

from earthgrep.aef import DIM, decode, quantise
from earthgrep.grid import E0, Cell, pack
from earthgrep_search.app import app
from earthgrep_search.change import Condition
from earthgrep_search.history.__main__ import main
from earthgrep_search.history.build import YEARS
from earthgrep_search.history.scope import StoreScopes
from earthgrep_search.history.store import HistoryStore
from earthgrep_search.scopes import ScopeTooBig
from earthgrep_search.sites import unpack_ids

TOKEN = {"X-Internal-Token": "test-token"}


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


@pytest.fixture(scope="module")
def store_dir(tmp_path_factory, year_layer_writer_module):
    """Three regions; 40 % of the cells turn into one of three place types from a random year on, or stop being one."""
    root = tmp_path_factory.mktemp("hist")
    rng = np.random.default_rng(11)
    types = unit(rng.normal(size=(3, DIM)))
    per_year: dict[int, dict] = {y: {} for y in YEARS}
    for ri, (name, n) in enumerate((("AA-1", 3000), ("AA-2", 2000), ("BB-1", 2500))):
        # real 40 m cell ids (UTM zone 19N, as tests/conftest.py), so sites can be drawn
        ids = np.array([pack(Cell(19, False, 40, 112_640 + 200 * ri + i // 100, 6_400 + i % 100)) for i in range(n)])
        ids = ids.astype(np.uint64)
        base = unit(rng.normal(size=(n, DIM)))
        changes = rng.random(n) < 0.4
        when = rng.integers(2018, 2026, n)
        kind = rng.integers(0, 3, n)
        back = rng.random(n) < 0.5  # half of them were the place type until `when`, and are not any more
        for y in YEARS:
            now = changes & ((y >= when) != back)
            v = np.where(now[:, None], unit(0.4 * base + types[kind]), base)
            per_year[y][name] = (ids, quantise(unit(v + 0.02 * rng.normal(size=(n, DIM)))))
    for y, regions in per_year.items():
        year_layer_writer_module(root, y, regions)
    scratch = root / "scratch"
    argv = ["build", str(root), "--out", str(root / "out"), "--scratch", str(scratch), "--coarse", "6"]
    argv += ["--fine", "5", "--dims", "16", "--sample", "3000", "--workers", "2", "--threads", "2", "--chunk", "128"]
    main(argv)
    return scratch / "store", types


def brute(st: HistoryStore, q: np.ndarray, yf: int, yt: int, regions: list[str]) -> dict:
    out = {}
    for r in regions:
        ids = np.asarray(st.column(r, "ids"))
        sf = decode(np.asarray(st.column(r, str(yf)))) @ q
        s_t = decode(np.asarray(st.column(r, str(yt)))) @ q
        for i, a, b in zip(ids.tolist(), sf.tolist(), s_t.tolist(), strict=True):
            out[i] = (a, b)
    return out


@pytest.mark.parametrize("direction", ["gained", "lost"])
def test_store_change_equals_brute_force(store_dir, direction):
    path, types = store_dir
    st = HistoryStore([path], threads=3)
    assert st.years == list(YEARS)
    q = types[1].astype(np.float32)
    every = brute(st, q, 2019, 2024, st.regions)
    lf, lt = 0.5, 0.5
    if direction == "gained":
        want = {i: b - a for i, (a, b) in every.items() if b >= lt and a < lf}
    else:
        want = {i: a - b for i, (a, b) in every.items() if a >= lf and b < lt}
    assert len(want) > 20
    kw = {"direction": direction, "line_from": lf, "line_to": lt, "top_cells": 10**6}
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=10**9, **kw)
    assert res.stats["exact"]
    assert not res.stats["capped"]
    assert sorted(res.ids.tolist()) == sorted(want)
    got = dict(zip(res.ids.tolist(), res.change.tolist(), strict=True))
    assert max(abs(got[i] - want[i]) for i in want) < 1e-5
    assert list(res.change) == sorted(res.change, reverse=True)

    # top cells only: the bound stops the scan early and the answer is still the brute-force top
    top = 15
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=10**9, **(kw | {"top_cells": top}))
    best = sorted(want.values(), reverse=True)[:top]
    assert np.allclose(sorted(res.change.tolist(), reverse=True), best, atol=1e-5)
    assert res.stats["exact"]

    # a row budget: capped, fewer rows read
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=1500, **kw)
    assert res.stats["capped"]
    assert not res.stats["exact"]
    assert res.stats["cells_scanned"] < sum(st.rows.values())


@pytest.mark.parametrize("direction", ["gained", "lost"])
def test_store_rank_thing_orders_by_the_anchor_years_score(store_dir, direction):
    """rank="thing": the same cells cross the lines, ranked by how much they are X in the year they must be X (Linus,
    10 Nov 2026: big swings like farm fields came first by change). The top-k bound still gives the exact top."""
    path, types = store_dir
    st = HistoryStore([path], threads=3)
    q = types[1].astype(np.float32)
    every = brute(st, q, 2019, 2024, st.regions)
    lf = lt = 0.5
    gained = direction == "gained"
    keep = {i: (a, b) for i, (a, b) in every.items() if (b >= lt and a < lf if gained else a >= lf and b < lt)}
    want = {i: (b if gained else a) for i, (a, b) in keep.items()}
    kw = {"direction": direction, "line_from": lf, "line_to": lt, "rank": "thing"}
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=10**9, top_cells=10**6, **kw)
    assert res.stats["rank"] == "thing"
    assert sorted(res.ids.tolist()) == sorted(want)
    key = res.score_to if gained else res.score_from
    assert list(key) == sorted(key, reverse=True)
    got = dict(zip(res.ids.tolist(), res.change.tolist(), strict=True))  # `change` stays the score change
    assert max(abs(got[i] - (abs(keep[i][1] - keep[i][0]))) for i in keep) < 1e-5
    top = 15
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=10**9, top_cells=top, **kw)
    key = res.score_to if gained else res.score_from
    assert np.allclose(sorted(key.tolist(), reverse=True), sorted(want.values(), reverse=True)[:top], atol=1e-5)
    assert res.stats["exact"]


def test_store_regions_and_conditions(store_dir):
    path, types = store_dir
    st = HistoryStore([path], threads=2)
    q = types[0].astype(np.float32)
    kw = {"direction": "gained", "line_from": 0.5, "line_to": 0.5, "max_rows": 10**9, "top_cells": 10**6}
    res = st.change(q, 2018, 2025, ["AA"], **kw)
    assert set(res.regions) <= {"AA-1", "AA-2"}
    every = brute(st, q, 2018, 2025, ["AA-1", "AA-2"])
    assert len(res.ids) == sum(1 for a, b in every.values() if b >= 0.5 and a < 0.5)
    with pytest.raises(KeyError):
        st.change(q, 2018, 2025, ["ZZ"], **kw)
    # a condition on the earlier year: it was not type 2 either
    c = Condition(types[2].astype(np.float32), "from", max=0.3)
    cres = st.change(q, 2018, 2025, ["AA-1"], conditions=(c,), **kw)
    v18 = decode(np.asarray(st.column("AA-1", "2018")))
    ids = np.asarray(st.column("AA-1", "ids"))
    cond = dict(zip(ids.tolist(), (v18 @ types[2]).tolist(), strict=True))
    assert len(cres.ids) > 0
    assert all(cond[i] < 0.3 for i in cres.ids.tolist())
    assert np.allclose(cres.conditions[:, 0], [cond[i] for i in cres.ids.tolist()], atol=1e-5)


def test_store_split_over_two_dirs(store_dir, tmp_path):
    """Files found in the first directory that has them (NVMe + an extra disk)."""
    path, types = store_dir
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    for f in path.iterdir():
        dst = (b if f.name.endswith((".2017", ".2018", ".2019")) else a) / f.name
        dst.symlink_to(f)
    st = HistoryStore([a, b])
    one = HistoryStore([path])
    q = types[1].astype(np.float32)
    kw = {"direction": "gained", "line_from": 0.5, "line_to": 0.5, "max_rows": 10**9, "top_cells": 100}
    assert st.change(q, 2017, 2023, ["ALL"], **kw).ids.tolist() == one.change(q, 2017, 2023, ["ALL"], **kw).ids.tolist()


def test_v1_change_from_store(monkeypatch, tmp_path, store_dir):
    path, types = store_dir
    monkeypatch.setenv("EARTHGREP_INDEX_DIR", str(tmp_path / "no-index"))
    monkeypatch.setenv("EARTHGREP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("EARTHGREP_WORKERS", "1")
    monkeypatch.setenv("SEARCH_INTERNAL_TOKEN", "test-token")
    monkeypatch.setenv("EARTHGREP_HISTORY_DIRS", json.dumps([str(path)]))
    monkeypatch.delenv("EARTHGREP_CHANGE", raising=False)
    q = types[1].astype(np.float32)
    body = {
        "vector": q.tolist(),
        "layer_from": "l40-2019",
        "layer_to": "l40-2024",
        "line_from": 0.5,
        "line_to": 0.5,
        "regions": ["ALL"],
        "k_sites": 5,
    }
    with TestClient(app) as c:
        t0 = time.time()
        while c.app.state.search.history is None and time.time() - t0 < 30:
            time.sleep(0.05)
        r = c.post("/v1/change", json=body, headers=TOKEN)
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["stats"]["mode"] == "store"
        assert out["stats"]["exact"] is True
        assert 1 <= len(out["sites"]) <= 5
        changes = [s["change"] for s in out["sites"]]
        assert changes == sorted(changes, reverse=True)
        s0 = out["sites"][0]
        assert s0["score_to"] >= 0.5 > s0["score_from"]
        assert s0.get("cells") is None  # only when asked for
        r = c.post("/v1/change", json=body | {"return_cells": True}, headers=TOKEN)
        assert r.status_code == 200, r.text
        for site in r.json()["sites"]:
            cells = site["cells"]
            assert 1 <= len(cells) <= 10
            assert cells[0]["score"] == pytest.approx(site["change"])  # best first: the site's best cell
            assert [c["score"] for c in cells] == sorted((c["score"] for c in cells), reverse=True)
        r = c.post("/v1/change", json=body | {"rank": "thing", "return_cells": True}, headers=TOKEN)
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["stats"]["rank"] == "thing"
        tos = [s["score_to"] for s in out["sites"]]
        assert tos == sorted(tos, reverse=True)  # most like X in the later year first
        for site in out["sites"]:
            assert site["change"] == pytest.approx(site["score_to"] - site["score_from"], abs=1e-5)
            assert site["cells"][0]["score"] == pytest.approx(site["change"])
        # a resolution the store was not built from: exact path, off on this box
        r = c.post("/v1/change", json=body | {"layer_from": "l320-2019", "layer_to": "l320-2024"}, headers=TOKEN)
        assert r.status_code == 501


# ---- polygon scopes (earthgrep_search.history.scope) ----

HIST_ROW0 = 112_640  # first row of the store fixture's cells (AA-1: rows +0 .. +29, cols 6,400 .. 6,499)


def utm_box(r0, r1, c0, c1, zone=19):
    t = Transformer.from_crs(32600 + zone, 4326, always_xy=True)
    xs = [E0 + c * 40 for c in (c0, c1, c1, c0)]
    ys = [r * 40 for r in (r0, r0, r1, r1)]
    return mapping(Polygon(list(zip(*t.transform(xs, ys), strict=True))))


HBOX = utm_box(HIST_ROW0 + 5, HIST_ROW0 + 25, 6_410, 6_460)  # 20 x 50 cells of AA-1


def in_hbox(ids) -> np.ndarray:
    u = unpack_ids(np.asarray(ids, np.uint64))
    rr, cc = u["row"] - HIST_ROW0, u["col"]
    return (rr >= 5) & (rr < 25) & (cc >= 6_410) & (cc < 6_460)


@pytest.mark.parametrize("direction", ["gained", "lost"])
def test_store_change_inside_a_polygon(store_dir, tmp_path, direction):
    path, types = store_dir
    st = HistoryStore([path], threads=2)
    ss = StoreScopes(tmp_path / "h", 10**9)
    rows = ss.rows(st, HBOX, ["AA-1", "AA-2", "ZZ-9"])  # the scope's regions; ZZ-9 is not in the store
    assert list(rows) == ["AA-1"]
    ids = np.asarray(st.column("AA-1", "ids"))
    assert in_hbox(ids[rows["AA-1"]]).all()
    assert len(rows["AA-1"]) == int(in_hbox(ids).sum()) > 100
    assert (tmp_path / "h" / st.build_id / "grid" / "AA-1.perm").is_file()
    again = StoreScopes(tmp_path / "h", 10**9).rows(st, HBOX, ["AA-1"])  # from disk
    np.testing.assert_array_equal(again["AA-1"], rows["AA-1"])
    with pytest.raises(ScopeTooBig):
        StoreScopes(tmp_path / "small", 10).rows(st, HBOX, ["AA-1"])

    q = types[1].astype(np.float32)
    lf = lt = 0.5
    kw = {"direction": direction, "line_from": lf, "line_to": lt, "max_rows": 10**9, "top_cells": 10**6}
    res = st.change(q, 2019, 2024, ["ALL"], rows=rows, **kw)
    every = {i: v for i, v in brute(st, q, 2019, 2024, ["AA-1"]).items() if in_hbox([i])[0]}
    if direction == "gained":
        want = {i: b - a for i, (a, b) in every.items() if b >= lt and a < lf}
    else:
        want = {i: a - b for i, (a, b) in every.items() if a >= lf and b < lt}
    assert len(want) > 3
    assert sorted(res.ids.tolist()) == sorted(want)
    assert res.stats["exact"]
    assert res.stats["regions"] == ["AA-1"]
    assert res.stats["cells_scanned"] <= len(rows["AA-1"])  # only the polygon's rows are read
    got = dict(zip(res.ids.tolist(), res.change.tolist(), strict=True))
    assert max(abs(got[i] - want[i]) for i in want) < 1e-5
    full = st.change(q, 2019, 2024, ["AA-1"], **kw)  # the whole region's answer, cut to the polygon: the same
    assert sorted(i for i in full.ids.tolist() if in_hbox([i])[0]) == sorted(want)
    assert st.change(q, 2019, 2024, ["ALL"], rows={}, **kw).ids.tolist() == []


def test_v1_change_with_a_scope(monkeypatch, tmp_path, store_dir):
    path, types = store_dir
    # the fixture's 2025 layer (<root>/index/l40-2025/b-2025/, the store's source) as the box's local layer
    src = path.parent.parent / "index" / "l40-2025" / "b-2025"
    local = tmp_path / "index" / "l40-2025" / "b-2025"
    local.mkdir(parents=True)
    for f in src.iterdir():
        (local / f.name).symlink_to(f)
    rng = np.random.default_rng(0)
    (local / "centroids.f32").write_bytes(unit(rng.normal(size=(8, DIM))).astype("<f4").tobytes())
    env = {
        "EARTHGREP_INDEX_DIR": tmp_path / "index",
        "EARTHGREP_LAYER": "l40-2025",
        "EARTHGREP_CACHE_DIR": tmp_path / "cache",
        "EARTHGREP_SCOPES": 1,
        "EARTHGREP_SCOPES_DIR": tmp_path / "scopes",
        "EARTHGREP_WORKERS": 1,
        "SEARCH_INTERNAL_TOKEN": "test-token",
        "EARTHGREP_HISTORY_DIRS": json.dumps([str(path)]),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    q = types[1].astype(np.float32)
    body = {"vector": q.tolist(), "layer_from": "l40-2019", "layer_to": "l40-2024", "line_from": 0.5}
    body |= {"line_to": 0.5, "k_sites": 50, "merge_m": 0}
    with TestClient(app) as c:
        t0 = time.time()
        while (c.app.state.search.history is None or c.app.state.search.build is None) and time.time() - t0 < 30:
            time.sleep(0.05)
        assert c.app.state.search.build is not None, c.get("/health").json().get("detail")
        info = c.post("/v1/scopes", json={"geometry": HBOX, "layer": "l40-2025"}, headers=TOKEN).json()
        assert info["regions"] == ["AA-1"]
        r = c.post("/v1/change", json=body | {"scope_id": info["scope_id"]}, headers=TOKEN)
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["stats"]["scope_id"] == info["scope_id"]
        assert out["stats"]["regions"] == ["AA-1"]
        assert out["stats"]["cells_scanned"] <= info["cells"]
        ids = [int(s["site_id"].rsplit(":", 1)[1]) for s in out["sites"]]
        assert ids
        assert in_hbox(ids).all()
        every = brute(c.app.state.search.history, q, 2019, 2024, ["AA-1"])
        best = max(b - a for i, (a, b) in every.items() if in_hbox([i])[0] and b >= 0.5 and a < 0.5)
        assert out["sites"][0]["change"] == pytest.approx(best, abs=1e-5)
        whole = c.post("/v1/change", json=body | {"regions": ["AA-1"]}, headers=TOKEN).json()
        assert whole["stats"]["scope_id"] is None
        assert whole["stats"]["cells_scanned"] > out["stats"]["cells_scanned"]
        assert c.post("/v1/change", json=body | {"scope_id": "sc-nope"}, headers=TOKEN).status_code == 422


def test_store_grids_warm_in_background_once(store_dir, tmp_path, monkeypatch):
    """StoreScopes.warm builds every region's grid (largest first) after deleting stale temp files; a request racing
    it waits for the region's build instead of building it a second time."""
    from earthgrep_search.history import scope as hscope

    path, _ = store_dir
    st = HistoryStore([path], threads=2)
    ss = StoreScopes(tmp_path / "h", 10**9)
    grid = ss.dir(st) / "grid"
    grid.mkdir(parents=True)
    stale = [grid / ".AA-1.12345.perm", grid / ".AA-1.12345.npz"]
    for f in stale:
        f.write_bytes(b"x" * 100)
        os.utime(f, (time.time() - 3600, time.time() - 3600))  # left by an earlier process
    fresh = grid / ".BB-1.999.perm"  # a build of this process, running now: kept
    fresh.write_bytes(b"x")

    built: list[str] = []
    real = hscope.write_grid

    def slow(name, chunks, out):
        built.append(name)
        time.sleep(0.3)
        real(name, chunks, out)

    monkeypatch.setattr(hscope, "write_grid", slow)
    t = threading.Thread(target=ss.warm, args=(st,))
    t.start()
    time.sleep(0.1)  # warm is building the largest region now
    rows = ss.rows(st, HBOX, ["AA-1"])  # waits for (or builds) AA-1's grid; never both
    t.join()
    assert sorted(built) == sorted(st.regions)  # every region exactly once
    assert built[0] == max(st.regions, key=lambda r: st.rows[r])
    assert not any(f.exists() for f in stale)
    assert fresh.exists()
    assert ss.progress == {"build_id": st.build_id, "regions": len(st.regions), "built": len(st.regions), "done": True}
    ids = np.asarray(st.column("AA-1", "ids"))
    assert len(rows["AA-1"]) == int(in_hbox(ids).sum())
    ss.warm(st)  # all on disk: nothing is built again
    assert len(built) == len(st.regions)


# ---- hot/cold tiers (docs/hot-cold-tiers.md): a region whose store files are not on disk is read from S3 ----

BBOX_COLD = utm_box(HIST_ROW0 + 405, HIST_ROW0 + 420, 6_410, 6_460)  # 15 x 50 cells of BB-1 (rows 400.. of the grid)


def tiers(store_dir, tmp_path):
    """(store with BB-1 hot, S3 layout with the whole store, local directory without BB-1's files)."""
    import shutil

    from earthgrep_search.remote import LocalStore

    path, _ = store_dir
    s3 = tmp_path / "s3" / "history" / "build" / "20261105T000000Z" / "store"
    shutil.copytree(path, s3)
    local = tmp_path / "nvme"
    shutil.copytree(path, local, ignore=shutil.ignore_patterns("BB-1.*"))
    return path, LocalStore(tmp_path / "s3"), local


@pytest.mark.parametrize("direction", ["gained", "lost"])
def test_store_cold_region_from_s3(store_dir, tmp_path, direction):
    from earthgrep_search.remote import MirrorCache

    full, s3, local = tiers(store_dir, tmp_path)
    _, types = store_dir
    q = types[2].astype(np.float32)
    kw = {"direction": direction, "line_from": 0.5, "line_to": 0.5, "max_rows": 10**9, "top_cells": 10**6}
    want = HistoryStore([full], threads=2).change(q, 2018, 2025, ["ALL"], **kw)

    alone = HistoryStore([local], threads=2)  # no store: BB-1 is left out, the rest still loads
    assert alone.regions == ["AA-1", "AA-2"]
    assert not alone.cold

    cache = MirrorCache()
    st = HistoryStore([local], threads=2, store=s3, mirror_root=tmp_path / "mirror", cache=cache)
    assert st.cold == {"BB-1"}
    assert st.regions == ["AA-1", "AA-2", "BB-1"]
    got = st.change(q, 2018, 2025, ["ALL"], **kw)
    assert got.stats["cold_regions"] == ["BB-1"]
    assert got.stats["s3_bytes"] > 0
    assert sorted(got.ids.tolist()) == sorted(want.ids.tolist())
    np.testing.assert_allclose(np.sort(got.change), np.sort(want.change), atol=1e-6)
    assert st.change(q, 2018, 2025, ["AA"], **kw).stats["s3_bytes"] == 0  # hot regions only: nothing from S3
    assert not any(f.pins.any() for f in st.mirror.files.values())  # the call's own lease is released

    forced = HistoryStore([full], threads=2, store=s3, mirror_root=tmp_path / "m2", force_cold=["BB-1"])
    assert forced.cold == {"BB-1"}
    again = forced.change(q, 2018, 2025, ["BB"], **kw)
    assert again.stats["s3_bytes"] > 0
    assert set(again.ids.tolist()) == {i for i, r in zip(want.ids.tolist(), want.regions, strict=True) if r == "BB-1"}

    # forced cold but no store to read it from: the files on disk still serve it, and the reason is kept for /health
    fallback = HistoryStore([full], threads=2, force_cold=["BB-1"])
    assert fallback.regions == ["AA-1", "AA-2", "BB-1"]
    assert not fallback.cold
    assert "no S3 store" in (fallback.cold_error or "")
    assert fallback.change(q, 2018, 2025, ["BB"], **kw).stats["s3_bytes"] == 0


def test_store_cold_region_inside_a_polygon(store_dir, tmp_path):
    from earthgrep_search.remote import MirrorCache

    full, s3, local = tiers(store_dir, tmp_path)
    _, types = store_dir
    hot = HistoryStore([full], threads=2)
    want = StoreScopes(tmp_path / "h-full", 10**9).rows(hot, BBOX_COLD, ["BB-1"])
    assert len(want["BB-1"]) > 100

    cache = MirrorCache()
    st = HistoryStore([local], threads=2, store=s3, mirror_root=tmp_path / "mirror", cache=cache)
    ss = StoreScopes(tmp_path / "h", 10**9)
    ss.warm(st)
    assert not (ss.dir(st) / "grid" / "BB-1.perm").exists()  # warm leaves cold regions to the first polygon
    with pytest.raises(ScopeTooBig):
        ss.rows(st, BBOX_COLD, ["BB-1"])  # a cold region needs a lease
    with cache.lease() as lease:
        rows = ss.rows(st, BBOX_COLD, ["BB-1"], lease)
        np.testing.assert_array_equal(rows["BB-1"], want["BB-1"])
        q = types[0].astype(np.float32)
        kw = {"direction": "gained", "line_from": 0.5, "line_to": 0.5, "max_rows": 10**9, "top_cells": 10**6}
        got = st.change(q, 2018, 2025, ["ALL"], rows=rows, lease=lease, **kw)
        exp = hot.change(q, 2018, 2025, ["ALL"], rows=want, **kw)
        assert sorted(got.ids.tolist()) == sorted(exp.ids.tolist())
