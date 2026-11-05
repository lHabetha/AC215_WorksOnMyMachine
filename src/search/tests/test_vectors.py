import numpy as np
import pytest
from pyproj import Transformer
from shapely.geometry import box, mapping

from earthgrep.aef import DIM, MASKED, decode
from earthgrep_search.vectors import SharedBlocks, TileGeo, VectorReader, locate_cells, sample_polygon


def test_locate_cells_uses_the_zone_band_of_the_cell_centre():
    # -72.0 is the 18/19 boundary: just east -> zone 19, just west -> zone 18
    epsg, x, y = locate_cells(np.array([-71.9999, -72.0001, -71.4]), np.array([41.5, 41.5, 41.5]), 40)
    assert epsg.tolist() == [32619, 32618, 32619]
    assert ((x - 160) % 40 == 20).all()
    assert (y % 40 == 20).all()
    for e, xx, yy in zip(epsg, x, y, strict=True):
        lon, _ = Transformer.from_crs(int(e), 4326, always_xy=True).transform(xx, yy)
        zone = int(e) - 32600
        assert -180 + 6 * (zone - 1) <= lon < -180 + 6 * zone


def test_locate_cells_point_inside_its_cell():
    lon, lat = np.array([-71.41234]), np.array([41.82345])
    epsg, x, y = locate_cells(lon, lat, 40)
    px, py = Transformer.from_crs(4326, int(epsg[0]), always_xy=True).transform(lon[0], lat[0])
    assert abs(px - x[0]) <= 20
    assert abs(py - y[0]) <= 20


def test_sample_polygon_caps_and_is_deterministic():
    g = box(-71.45, 41.45, -71.43, 41.46)  # ~1.7 km x 1.1 km: ~1,100 cells
    lon, lat = sample_polygon(g, 25, 40, "k")
    assert len(lon) == 25
    assert all(g.contains_properly(__import__("shapely").Point(a, b)) for a, b in zip(lon, lat, strict=True))
    lon2, _ = sample_polygon(g, 25, 40, "k")
    assert np.array_equal(lon, lon2)
    tiny = box(-71.45, 41.45, -71.4499, 41.4501)  # smaller than a cell: the cell under it
    assert len(sample_polygon(tiny, 25, 40, "t")[0]) == 1


class FakeTiles:
    """One south-up 40 m tile in UTM 19N whose stored value at (row, col) encodes the position."""

    def __init__(self):
        self.epsg = np.array([32619])
        self.bounds = np.array([[254_240.0, 4_505_600.0, 336_160.0, 4_587_520.0]])
        self.urls = ["fake://tile"]

    def find(self, epsg, x, y):
        b = self.bounds[0]
        ok = (epsg == 32619) & (b[0] <= x) & (x < b[2]) & (b[1] <= y) & (y < b[3])
        return np.where(ok, 0, -1)


def fake_block(row, col):
    rng = np.random.default_rng(row * 7 + col)
    arr = rng.integers(-127, 128, size=(1024, 1024, DIM), dtype=np.int8)
    arr[0, 0] = MASKED
    return arr


@pytest.fixture
def reader(tmp_path, monkeypatch):
    vr = VectorReader(tmp_path, ram_blocks=2, disk_gb=0)
    vr._tiles = FakeTiles()  # ty: ignore[invalid-assignment]
    geo = TileGeo((40.0, 0.0, 254_240.0, 0.0, 40.0, 4_505_600.0), 2048, 2048, 1024, 1024)
    monkeypatch.setattr(vr.blocks, "tile_geo", lambda url: geo)
    monkeypatch.setattr(vr.blocks, "_fetch", lambda b: fake_block(b[1], b[2]))
    return vr


def utm_to_ll(x, y):
    return Transformer.from_crs(32619, 4326, always_xy=True).transform(x, y)


def test_read_cells_picks_row_col_south_up(reader):
    # cell (row 1500, col 10) of the south-up tile: block (1, 0), offset (476, 10)
    lon, lat = utm_to_ll(254_240 + 10.5 * 40, 4_505_600 + 1500.5 * 40)
    got = reader.read_cells(np.array([lon, -100.0]), np.array([lat, 40.0]))
    assert np.array_equal(got[0], fake_block(1, 0)[476, 10])
    assert (got[1] == MASKED).all()  # no tile there


def test_vectors_points_and_polygons(reader):
    lon, lat = utm_to_ll(254_240 + 300.5 * 40, 4_505_600 + 200.5 * 40)
    masked_lon, masked_lat = utm_to_ll(254_240 + 20, 4_505_600 + 20)  # cell (0, 0): masked
    x0, y0 = 254_240 + 400 * 40, 4_505_600 + 400 * 40
    w, s = utm_to_ll(x0, y0)
    e, n = utm_to_ll(x0 + 400, y0 + 400)  # ~10 x 10 cells
    items = reader.vectors(
        [{"id": "a", "lon": lon, "lat": lat}, {"id": 2, "lon": masked_lon, "lat": masked_lat}],
        [{"id": "poly", "geometry": mapping(box(w, s, e, n))}],
        max_cells=25,
    )
    a, m, poly = items
    assert a["valid"]
    assert a["n_cells"] == 1
    assert np.array_equal(np.array(a["vector"], np.float32), decode(fake_block(0, 0)[200, 300][None])[0])
    assert m == {"id": 2, "lon": masked_lon, "lat": masked_lat, "n_cells": 0, "vector": None, "valid": False}
    assert poly["valid"]
    assert poly["n_cells"] == 25
    assert abs(np.linalg.norm(poly["vector"]) - 1) < 1e-6


def test_block_cache_lru_and_disk(tmp_path, monkeypatch):
    vr = VectorReader(tmp_path, ram_blocks=1, disk_gb=1)
    geo = TileGeo((40.0, 0.0, 0.0, 0.0, 40.0, 0.0), 2048, 2048, 1024, 1024)
    monkeypatch.setattr(vr.blocks, "tile_geo", lambda url: geo)
    calls = []

    class FakeSrc:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, band, window):
            calls.append((band, window.col_off))
            return np.full((1024, 1024), band, np.int8)

    monkeypatch.setattr(vr.blocks, "_open", lambda url: FakeSrc())
    b1, b2 = ("u", 0, 0), ("u", 0, 1)
    got = vr.blocks.get_many([b1, b1, b2])
    assert len(calls) == 2 * DIM  # each block once, one request per band
    assert sorted(calls) == sorted((band, col) for band in range(1, DIM + 1) for col in (0, 1024))
    assert got[b1].shape == (1024, 1024, DIM)
    assert got[b1][5, 7].tolist() == list(range(1, DIM + 1))  # band i -> channel i - 1
    vr.blocks.get_many([b2])  # RAM hit
    vr.blocks.get_many([b1])  # evicted from RAM (size 1), read back from disk
    assert len(calls) == 2 * DIM
    assert vr.blocks.stats["ram_hits"] == 1
    assert vr.blocks.stats["disk_hits"] == 1


def _small_blocks(vr, monkeypatch, calls=None):
    """Tiny 8 x 8 px blocks from a fake COG, so tests can fill and evict the disk cache quickly."""
    geo = TileGeo((40.0, 0.0, 0.0, 0.0, 40.0, 0.0), 2048, 2048, 8, 8)
    monkeypatch.setattr(vr.blocks, "tile_geo", lambda url: geo)

    class FakeSrc:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, band, window):
            if calls is not None:
                calls.append(band)
            return np.full((8, 8), band, np.int8)

    monkeypatch.setattr(vr.blocks, "_open", lambda url: FakeSrc())


def test_block_cache_parallel_eviction_on_a_full_disk(tmp_path, monkeypatch):
    # A full disk cache and many blocks fetched at once: every read thread evicts. The evictors used to stat files
    # another thread had just deleted, and the request failed with FileNotFoundError (500 on eg-core, 20 Oct 2026).
    vr = VectorReader(tmp_path, ram_blocks=0, disk_gb=3 * (8 * 8 * DIM + 128) / 1e9, threads=16, band_threads=16)
    _small_blocks(vr, monkeypatch)
    for rnd in range(5):
        blocks = [("u", rnd, c) for c in range(64)]
        got = vr.blocks.get_many(blocks)
        assert len(got) == 64
        assert all(a[0, 0].tolist() == list(range(1, DIM + 1)) for a in got.values())
    assert vr.blocks.disk_dir is not None
    left = list(vr.blocks.disk_dir.glob("*.npy"))
    assert 1 <= len(left) <= 3


def test_block_cache_evict_skips_files_that_vanished(tmp_path, monkeypatch):
    vr = VectorReader(tmp_path, ram_blocks=0, disk_gb=1e-9)
    d = vr.blocks.disk_dir
    assert d is not None
    for i in range(3):
        np.save(d / f"b{i}.npy", np.zeros(10, np.int8))
    real_glob = type(d).glob
    monkeypatch.setattr(type(d), "glob", lambda self, pat: [*real_glob(self, pat), self / "gone.npy"])
    vr.blocks._evict_disk()  # must not raise on gone.npy
    assert list(real_glob(d, "*.npy")) == []


def test_block_cache_refetches_a_block_evicted_after_exists(tmp_path, monkeypatch):
    vr = VectorReader(tmp_path, ram_blocks=0, disk_gb=1)
    calls = []
    _small_blocks(vr, monkeypatch, calls)
    b = ("u", 0, 0)
    vr.blocks.get_many([b])
    assert len(calls) == DIM
    import earthgrep_search.vectors as vmod

    def gone(*a, **k):
        raise FileNotFoundError("evicted by another thread")

    monkeypatch.setattr(vmod.np, "load", gone)
    got = vr.blocks.get_many([b])  # exists() saw the file, load() did not: read it from the source again
    assert got[b][0, 0].tolist() == list(range(1, DIM + 1))
    assert len(calls) == 2 * DIM


def test_readers_share_one_ram_and_disk_budget(tmp_path, monkeypatch):
    """Readers of several years with a SharedBlocks: their RAM and disk together stay within the one budget."""
    block = 8 * 8 * DIM + 128  # one small .npy
    shared = SharedBlocks(ram_blocks=2, disk_gb=3 * block / 1e9)
    readers = [VectorReader(tmp_path / f"l40-{y}", year=y, ram_blocks=99, disk_gb=99, shared=shared) for y in (17, 18)]
    for vr in readers:
        _small_blocks(vr, monkeypatch)
        assert vr.blocks.disk_bytes == shared.disk.bytes
    for rnd in range(3):
        for vr in readers:
            vr.blocks.get_many([(f"u{vr.year}", rnd, c) for c in range(2)])
    assert len(shared.ram) == 2  # not 2 per reader
    on_disk = [f for vr in readers if vr.blocks.disk_dir for f in vr.blocks.disk_dir.glob("*.npy")]
    assert 1 <= len(on_disk) <= 3  # 12 fetched, at most 3 kept over both readers
    assert shared.disk.used() <= shared.disk.bytes
    # a reader without the shared budget keeps its own
    own = VectorReader(tmp_path / "own", ram_blocks=1, disk_gb=1)
    assert own.blocks.ram is not shared.ram
    assert own.blocks.disk is not shared.disk
