import numpy as np
import pytest
from pyproj import Transformer
from shapely.geometry import box, mapping

from earthgrep.aef import DIM, decode
from earthgrep.grid import Cell, pack
from earthgrep_search import sample, scanv2
from earthgrep_search.cellcache import CellCache, lookup_cells
from earthgrep_search.index import load_build, resolve_build_dir
from earthgrep_search.sites import cell_centres
from earthgrep_search.vectors import MASKED, TileGeo, VectorReader


@pytest.fixture
def build(synthetic_index):
    return load_build(resolve_build_dir(synthetic_index, "l40-2024"), "l40-2024")


def stored(build):
    """cell id -> stored int8 vector, read the plain way."""
    out = {}
    for r, name in enumerate(build.regions):
        raw = np.fromfile(build.path / f"{name}.bin", dtype=np.uint8)
        for c in np.flatnonzero(build.counts[r]):
            off, n = build.offsets[r, c], build.counts[r, c]
            vec = raw[off : off + n * DIM].view(np.int8).reshape(n, DIM)
            for i, cid in enumerate(raw[off + n * DIM : off + n * (DIM + 8)].view("<u8").tolist()):
                out[cid] = vec[i]
    return out


def test_sample_is_seeded_distinct_and_in_scope(build):
    scope = scanv2.region_scope(build, [1])  # US-BB, 1,500 cells
    ids, vecs = sample.read_sample(build, scope, 200, seed=3, exclude=[], exclude_m=500)
    again, _ = sample.read_sample(build, scope, 200, seed=3, exclude=[], exclude_m=500)
    other, _ = sample.read_sample(build, scope, 200, seed=4, exclude=[], exclude_m=500)
    assert np.array_equal(ids, again)
    assert not np.array_equal(ids, other)
    assert len(set(ids.tolist())) == 200
    ref = stored(build)
    assert all(np.array_equal(ref[i], v) for i, v in zip(ids.tolist(), vecs, strict=True))
    all_ids, _ = sample.read_sample(build, scope, 10_000, seed=0, exclude=[], exclude_m=500)
    assert len(all_ids) == 1500  # n > scope: every cell once
    pages = sample.sample_pages(build, scope, 200, 3)
    assert set(pages) <= set(scope.regions)
    assert 0 < sum(len(v) for v in pages.values()) <= 4 * 200  # a vector and an id per cell, each in <= 2 pages


def test_sample_excludes_cells_near_yes_places(build):
    scope = scanv2.region_scope(build, [0])
    ids, _ = sample.read_sample(build, scope, 3000, seed=0, exclude=[], exclude_m=0)
    lon, lat, _ = cell_centres(ids[:1])
    near, _ = sample.read_sample(build, scope, 3000, seed=0, exclude=[(lon[0], lat[0])], exclude_m=500)
    assert ids[0] not in near.tolist()
    assert 0 < len(ids) - len(near) < 3000  # only cells within 500 m dropped
    assert set(near.tolist()) <= set(ids.tolist())


def test_cell_ids_round_trip():
    ids = np.array([pack(Cell(19, False, 40, 112_640 + i, 6_400 + 3 * i)) for i in range(5)], np.uint64)
    lon, lat, _ = cell_centres(ids)
    assert np.array_equal(sample.cell_ids(lon, lat, 40), ids)


class FakeTiles:
    epsg = np.array([32619])
    urls = ("fake://tile",)

    def find(self, epsg, x, y):
        ok = (epsg == 32619) & (x >= 254_240) & (x < 336_160) & (y >= 4_505_600) & (y < 4_587_520)
        return np.where(ok, 0, -1)


def fake_block(row, col):
    arr = np.random.default_rng(row * 7 + col).integers(-127, 128, size=(1024, 1024, DIM), dtype=np.int8)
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


def ll(x, y):
    return Transformer.from_crs(32619, 4326, always_xy=True).transform(x, y)


def test_example_cells_point_and_outline(reader):
    lon, lat = ll(254_240 + 300.5 * 40, 4_505_600 + 200.5 * 40)
    mlon, mlat = ll(254_240 + 20, 4_505_600 + 20)  # masked cell
    x0, y0 = 254_240 + 400 * 40, 4_505_600 + 400 * 40
    poly = mapping(box(*ll(x0, y0), *ll(x0 + 400, y0 + 400)))
    pts = [{"id": "a", "lon": lon, "lat": lat}, {"id": "m", "lon": mlon, "lat": mlat}]
    (pi, pv, _), (mi, _, _), (gi, gv, gc) = sample.example_cells(reader, pts, [{"geometry": poly}], 25, 20)
    assert len(pi) == 1
    assert np.array_equal(pv[0], fake_block(0, 0)[200, 300])
    assert np.array_equal(pi, sample.cell_ids(np.array([lon]), np.array([lat]), 40))
    assert len(mi) == 0
    assert len(gi) == 20  # 25 cells sampled, the 20 closest to their mean kept
    assert list(gc) == sorted(gc, reverse=True)
    m = decode(reader.read_cells(*cell_centres(gi)[:2]))
    np.testing.assert_allclose(decode(gv), m, atol=1e-6)  # ids point at the cells whose vectors came back


def test_cell_cache_ring_and_lookup_fallback(reader):
    cache = CellCache(2)
    v = np.arange(3 * 64, dtype=np.int8).reshape(3, 64)
    cache.put("l", np.array([1, 2, 3], np.uint64), v)
    got, found = cache.get("l", np.array([1, 2, 3, 4]))
    assert found.tolist() == [False, True, True, False]
    assert np.array_equal(got[1:3], v[1:])
    assert len(cache) == 2

    class State:
        cells = cache

        def reader(self, layer):
            return reader

    lon, lat = ll(254_240 + 300.5 * 40, 4_505_600 + 200.5 * 40)
    cid = int(sample.cell_ids(np.array([lon]), np.array([lat]), 40)[0])
    vecs, found = lookup_cells(State(), "l", np.array([3, cid, 99], np.uint64))
    assert found.tolist() == [True, True, False]  # 99: outside every tile
    assert np.array_equal(vecs[1], fake_block(0, 0)[200, 300])
    assert cache.get("l", np.array([cid]))[1].all()


def test_vectors_return_cells_route(reader, synthetic_index, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from earthgrep_search.app import app

    for k, v in {"EARTHGREP_INDEX_DIR": synthetic_index, "EARTHGREP_CACHE_DIR": tmp_path / "c"}.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.setenv("EARTHGREP_ALLOW_NO_TOKEN", "1")
    monkeypatch.setenv("EARTHGREP_WORKERS", "1")
    with TestClient(app) as c:
        st = c.app.state.search
        st.readers["l40-2024"] = reader
        lon, lat = ll(254_240 + 300.5 * 40, 4_505_600 + 200.5 * 40)
        body = {"points": [{"id": "a", "lon": lon, "lat": lat}], "return_cells": True}
        r = c.post("/v1/vectors", json=body)
        assert r.status_code == 200, r.text
        (item,) = r.json()["items"]
        assert item["valid"]
        assert len(item["cells"]) == 1
        cid = item["cells"][0]["cell_id"]
        vecs, found = st.cells.get("l40-2024", np.array([cid], np.uint64))
        assert found.all()
        np.testing.assert_allclose(decode(vecs)[0], item["vector"], atol=1e-6)
        assert c.post("/v1/vectors", json=body | {"return_cells": False}).json()["items"][0]["cells"] is None
