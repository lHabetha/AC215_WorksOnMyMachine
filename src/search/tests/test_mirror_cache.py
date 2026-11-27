"""The remote-layer mirror cache (earthgrep_search.remote): page fetches, LRU eviction under a byte cap and a free-space
floor, pins that keep a running scan's pages, polygon masks on remote layers, and a restart that reuses the disk.

The synthetic regions are a few hundred KB, so the tests shrink pages to 4 KiB and chunks to 16 KiB."""

import os
import sys
import threading
import time

import numpy as np
import pytest
from pyproj import Transformer
from shapely.geometry import Polygon, mapping

from earthgrep.grid import E0
from earthgrep_search import remote, scanv2, scopes
from earthgrep_search.index import Scanner, load_build, plan
from earthgrep_search.remote import CacheFull, LocalStore, Mirror, MirrorCache, plan_pages, prune
from earthgrep_search.sites import unpack_ids

ROW0 = 4_505_600 // 40  # first row of the synthetic index (tests/conftest.py write_index)
BIG = {"US-AA": 30_000, "US-BB": 15_000, "US-NONE": 500}  # 2.2 MB and 1.1 MB per layer


def utm_box(r0, r1, c0, c1, zone=19):
    t = Transformer.from_crs(32600 + zone, 4326, always_xy=True)
    xs = [E0 + c * 40 for c in (c0, c1, c1, c0)]
    ys = [r * 40 for r in (r0, r0, r1, r1)]
    return mapping(Polygon(list(zip(*t.transform(xs, ys), strict=True))))


BOX = utm_box(ROW0 + 5, ROW0 + 15, 6420, 6440)  # 10 x 20 cells of US-AA


@pytest.fixture(autouse=True)
def small_pages(monkeypatch):
    monkeypatch.setattr(remote, "PAGE", 4096)
    monkeypatch.setattr(remote, "CHUNK_PAGES", 4)
    monkeypatch.setattr(remote, "CHUNK", 4 * 4096)


@pytest.fixture
def store(tmp_path, index_writer):
    for i, layer in enumerate(("l40-2017", "l40-2018")):
        index_writer(tmp_path / "store" / "index", k=64, cells=BIG, seed=i + 2, layer=layer)
    return LocalStore(tmp_path / "store")


def q_of(seed):
    q = np.random.default_rng(seed).normal(size=64).astype(np.float32)
    return q / np.linalg.norm(q)


def scan(build, q, frac=0.3):
    p = plan(build, q, build.region_index(["US"]), scan_fraction=frac, min_cells=0)
    got, _ = Scanner(build, 1).run(p, q[None, :], 50)
    return p, got[0]


def same(a, b):
    for x, y in zip(a, b, strict=True):
        np.testing.assert_array_equal(x, y)


def open_layer(store, root, layer, cache):
    m = Mirror(store, root, layer, "test-k16-build", threads=4, max_gap=0, cache=cache)
    return m, load_build(m.materialize(), layer, remote=True)


def allocated(path):
    return os.stat(path).st_blocks * 512


# remote.punch_hole frees blocks with Linux fallocate (the search box and CI); macOS has no fallocate, so there the
# evicted pages keep their blocks and only the disk-usage asserts are skipped (make ci-local on a Mac, D45).
HOLES = sys.platform == "linux"


def test_eviction_frees_least_recently_used_and_refetches(store, tmp_path):
    cache = MirrorCache(max_bytes=1_500_000)
    m17, b17 = open_layer(store, tmp_path / "mirror", "l40-2017", cache)
    m18, b18 = open_layer(store, tmp_path / "mirror", "l40-2018", cache)
    o17 = load_build(tmp_path / "store/index/l40-2017/test-k16-build", "l40-2017")
    q = q_of(1)

    p17, want17 = scan(o17, q)
    first = m17.fetch(b17, plan(b17, q, p17.regions, 0.3, 0))
    assert first["requests"] > 0
    assert first["evicted"] == 0
    same(scan(b17, q)[1], want17)
    disk = allocated(m17.path / "US-AA.bin")
    assert cache.used == sum(st.bytes for st in m17.files.values()) <= cache.max_bytes

    time.sleep(0.01)  # 2018 is used later: 2017's chunks are the least recently used
    p18 = plan(b18, q, b18.region_index(["US"]), 0.3, 0)
    got = m18.fetch(b18, p18)
    assert got["evicted"] > 0
    assert cache.used <= cache.max_bytes
    assert cache.evicted == got["evicted"]
    assert not HOLES or allocated(m17.path / "US-AA.bin") < disk  # holes punched
    assert not any(st.pins.any() for m in (m17, m18) for st in m.files.values())  # no lease held

    # the evicted pages are fetched again, and the scan is still exact
    again = m17.fetch(b17, plan(b17, q, p17.regions, 0.3, 0))
    assert again["requests"] > 0
    same(scan(b17, q)[1], want17)
    assert m17.fetch(b17, plan(b17, q, p17.regions, 0.3, 0))["requests"] == 0  # cached now


def test_pinned_pages_are_never_evicted(store, tmp_path):
    cache = MirrorCache(max_bytes=1_500_000)
    m17, b17 = open_layer(store, tmp_path / "mirror", "l40-2017", cache)
    m18, b18 = open_layer(store, tmp_path / "mirror", "l40-2018", cache)
    q = q_of(2)
    p17 = plan(b17, q, b17.region_index(["US"]), 0.4, 0)
    p18 = plan(b18, q, b18.region_index(["US"]), 0.3, 0)
    with cache.lease() as lease:  # a running scan of 2017
        m17.fetch(b17, p17, lease=lease)
        pinned = {k: st.have.copy() for k, st in m17.files.items()}
        with pytest.raises(CacheFull) as full:
            m18.fetch(b18, p18)
        assert full.value.reason == "pinned"  # transient: the app sends Retry-After
        assert full.value.retry_after == remote.RETRY_AFTER_S
        assert "pinned by running queries" in str(full.value)
        assert {k: st.have.copy() for k, st in m17.files.items()}.keys() == pinned.keys()
        for k, st in m17.files.items():
            np.testing.assert_array_equal(st.have, pinned[k])  # nothing of the pinned scan was touched
        assert cache.reserved == 0
        assert not any(st.busy.any() for st in m18.files.values())
    got = m18.fetch(b18, p18)  # released: 2017 makes room now
    assert got["evicted"] > 0
    assert cache.used <= cache.max_bytes


def test_free_space_floor(store, tmp_path):
    free = {"bytes": 10**12}
    cache = MirrorCache(min_free=200_000, free=lambda _path: free["bytes"])
    m17, b17 = open_layer(store, tmp_path / "mirror", "l40-2017", cache)
    q = q_of(3)
    m17.fetch(b17, plan(b17, q, b17.region_index(["US"]), 0.5, 0))
    used = cache.used
    assert used > 300_000
    free["bytes"] = 1_200_000  # the disk filled up meanwhile (the change store being copied)
    got = m17.fetch(b17, plan(b17, -q, b17.region_index(["US"]), 0.5, 0))
    assert got["evicted"] > 0  # made room to stay above the floor
    free["bytes"] = 10_000  # below the floor even with the cache empty
    with pytest.raises(CacheFull) as full:
        m17.fetch(b17, plan(b17, q, b17.region_index(["US"]), 1.0, 0))
    assert full.value.reason == "floor"  # a retry does not help: no Retry-After
    assert full.value.retry_after is None
    assert "free-space floor is reached" in str(full.value)


def test_scans_stay_exact_while_another_layer_evicts(store, tmp_path):
    """The safety property: a scan holding its lease never reads a punched hole, however hard others evict."""
    cache = MirrorCache(max_bytes=1_200_000)
    m17, b17 = open_layer(store, tmp_path / "mirror", "l40-2017", cache)
    m18, b18 = open_layer(store, tmp_path / "mirror", "l40-2018", cache)
    o17 = load_build(tmp_path / "store/index/l40-2017/test-k16-build", "l40-2017")
    stop, errors = threading.Event(), []

    def churn():
        i = 0
        while not stop.is_set():
            try:
                m18.fetch(b18, plan(b18, q_of(100 + i), b18.region_index(["US"]), 0.2, 0))
            except CacheFull:
                pass
            except Exception as e:  # pragma: no cover - reported below
                errors.append(e)
            i += 1

    t = threading.Thread(target=churn)
    t.start()
    try:
        for i in range(12):
            q = q_of(i)
            p, want = scan(o17, q, 0.25)
            with cache.lease() as lease:
                try:
                    m17.fetch(b17, plan(b17, q, p.regions, 0.25, 0), lease=lease)
                except CacheFull:
                    continue
                time.sleep(0.005)  # let the other layer try to evict meanwhile
                same(scan(b17, q, 0.25)[1], want)
    finally:
        stop.set()
        t.join()
    assert not errors
    assert cache.used <= cache.max_bytes


def test_concurrent_fetches_of_one_layer_download_once(store, tmp_path):
    class Slow(LocalStore):
        calls = 0

        def get_range(self, key, start, end):
            Slow.calls += 1
            time.sleep(0.002)
            return super().get_range(key, start, end)

    slow = Slow(tmp_path / "store")
    m17, b17 = open_layer(slow, tmp_path / "mirror", "l40-2017", MirrorCache())
    p = plan(b17, q_of(4), b17.region_index(["US"]), 1.0, 0)
    Slow.calls = 0
    out = []
    ts = [threading.Thread(target=lambda: out.append(m17.fetch(b17, p))) for _ in range(3)]
    for th in ts:
        th.start()
    for th in ts:
        th.join()
    total = sum(st.size for st in m17.files.values())
    assert sum(o["bytes"] for o in out) <= total + 3 * remote.PAGE  # every page downloaded once
    assert m17.fetch(b17, p)["requests"] == 0


def test_restart_reuses_the_disk_and_prunes_old_mirrors(store, tmp_path):
    cache = MirrorCache()
    m17, b17 = open_layer(store, tmp_path / "mirror", "l40-2017", cache)
    p = plan(b17, q_of(5), b17.region_index(["US"]), 0.3, 0)
    m17.fetch(b17, p)
    again = MirrorCache()
    m2, b2 = open_layer(store, tmp_path / "mirror", "l40-2017", again)
    assert again.used == cache.used > 0
    assert m2.fetch(b2, p)["requests"] == 0

    # a crash between pwrite and the bitmap: the unaccounted pages are punched out at the next start
    (m17.path / "US-BB.pages").unlink()
    with open(m17.path / "US-BB.bin", "r+b") as f:
        f.write(b"\1" * 200_000)
    MirrorCache().register(Mirror(store, tmp_path / "mirror", "l40-2017", "test-k16-build"))
    assert not HOLES or allocated(m17.path / "US-BB.bin") < 100_000

    # an old-format mirror (cluster bitmaps, no .format) is deleted; so is an older build
    (m17.path / ".format").unlink()
    Mirror(store, tmp_path / "mirror", "l40-2017", "test-k16-build")
    assert not m17.path.exists()
    old = tmp_path / "mirror" / "l40-2018" / "old-build"
    old.mkdir(parents=True)
    (old / ".complete").write_text("x")
    assert prune(tmp_path / "mirror", {"l40-2018": "test-k16-build"}) == [old]


def test_polygon_mask_on_a_remote_layer(store, tmp_path, index_writer):
    """A mask made on a remote layer (extents from a local one) equals the mask made on a local copy, and its scan
    downloads only the masked cells' pages."""
    local = load_build(index_writer(tmp_path / "local", k=64, cells=BIG, seed=0), "l40-2024")
    original = load_build(tmp_path / "store/index/l40-2017/test-k16-build", "l40-2017")
    cache = MirrorCache()
    m17, b17 = open_layer(store, tmp_path / "mirror", "l40-2017", cache)
    ss = scopes.ScopeStore(tmp_path / "scopes", 10**9, 10**9)
    fetched = []
    info = ss.create(
        b17, BOX, "box", extents=local, prepare=lambda regs: fetched.append(m17.fetch_ids(b17, regs))
    )  # fmt: skip
    assert info["cells"] == 200
    assert info["regions"] == ["US-AA"]
    assert fetched
    assert fetched[0]["bytes"] < (tmp_path / "store/index/l40-2017/test-k16-build/US-AA.bin").stat().st_size
    want = scopes.ScopeStore(tmp_path / "scopes-local", 10**9, 10**9).create(original, BOX, "box")
    assert want["cells"] == 200
    sid, wid = info["scope_id"], want["scope_id"]
    rows = np.fromfile(tmp_path / "scopes" / "l40-2017" / sid / "US-AA.rows", "<u4")
    np.testing.assert_array_equal(rows, np.fromfile(tmp_path / "scopes-local" / "l40-2017" / wid / "US-AA.rows", "<u4"))

    got = ss.get(b17, sid)
    assert got is not None
    scope = got[1]
    q = q_of(6)
    p = scanv2.plan_scope(b17, q, scope, 200)
    pages = plan_pages(b17, p, scope)
    whole = plan_pages(b17, p)
    assert sum(len(v) for v in pages.values()) < sum(len(v) for v in whole.values())
    m17.fetch(b17, p, scope=scope)
    sc = Scanner(b17, 1)
    res = scanv2.find_sites(b17, sc, scope, q, cells=200, k_sites=500, top=200, merge_m=0, return_cells=True)
    oscope = scopes.ScopeStore(tmp_path / "scopes-local", 10**9, 10**9).get(original, wid)
    assert oscope is not None
    ores = scanv2.find_sites(
        original, Scanner(original, 1), oscope[1], q, cells=200, k_sites=500, top=200, merge_m=0, return_cells=True
    )
    np.testing.assert_array_equal(res.best[1], ores.best[1])
    np.testing.assert_array_equal(res.best[0], ores.best[0])
    u = unpack_ids(res.best[1])
    assert ((u["row"] >= ROW0 + 5) & (u["row"] < ROW0 + 15) & (u["col"] >= 6420) & (u["col"] < 6440)).all()
    assert res.sites == ores.sites


def test_stats_report_free_space_without_waiting_for_the_lock(tmp_path):
    """/health reads the stats while start-up registration or an eviction holds the cache's lock: no waiting."""
    cache = MirrorCache(max_bytes=10**9, min_free=5_000, free=lambda _p: 4_000, root=tmp_path / "mirror" / "not-yet")
    held, done = threading.Event(), threading.Event()

    def hold():
        with cache.cond:
            held.set()
            done.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(5)
    try:
        t0 = time.perf_counter()
        got = cache.stats()
        assert time.perf_counter() - t0 < 0.5
    finally:
        done.set()
        t.join()
    assert got["free_bytes"] == 4_000
    assert got["min_free_bytes"] == 5_000
    assert got["at_floor"] is True
    assert got["used_bytes"] == got["reserved_bytes"] == 0
    assert MirrorCache().stats()["free_bytes"] is None  # no root: unknown


def test_cache_full_status_and_retry_after():
    """503 either way (older agents); Retry-After only for the transient "pinned" case."""
    from earthgrep_search.app import _cache_full

    pinned = _cache_full(CacheFull("pinned", "pinned", remote.RETRY_AFTER_S))
    assert pinned.status_code == 503
    assert pinned.headers == {"Retry-After": str(remote.RETRY_AFTER_S)}
    for reason in ("floor", "cap"):
        e = _cache_full(CacheFull(reason, reason))
        assert e.status_code == 503
        assert e.headers is None
