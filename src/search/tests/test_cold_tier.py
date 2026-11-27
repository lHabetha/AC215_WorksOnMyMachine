"""Hot/cold tiers (docs/hot-cold-tiers.md): a local layer whose cold regions' files are not on disk reads them from
S3 on demand, with the same answers as a full local copy; hot-only searches download nothing; the EARTHGREP_COLD_FROM_S3
switch sends the cold countries to S3 while their files are still on disk; polygon scopes on cold regions."""

import numpy as np
from fastapi.testclient import TestClient
from pyproj import Transformer
from shapely.geometry import Polygon, mapping

from earthgrep.grid import E0
from earthgrep_search.app import app

ROW0 = 4_505_600 // 40
CELLS = {"US-AA": 3000, "CA-BB": 1500, "US-NONE": 500}  # CA-BB: a region of a cold country (Canada)
BUILD = "l40-2024/test-k16-build"


def utm_box(r0, r1, c0, c1, zone=19):
    t = Transformer.from_crs(32600 + zone, 4326, always_xy=True)
    xs = [E0 + c * 40 for c in (c0, c1, c1, c0)]
    ys = [r * 40 for r in (r0, r0, r1, r1)]
    return mapping(Polygon(list(zip(*t.transform(xs, ys), strict=True))))


BOX_CA = utm_box(ROW0 + 205, ROW0 + 215, 6420, 6440)  # 10 x 20 cells of CA-BB (the 2nd region starts 200 rows up)


def client(monkeypatch, tmp_path, index_dir, **env):
    base = {
        "EARTHGREP_INDEX_DIR": index_dir,
        "EARTHGREP_CACHE_DIR": tmp_path / "cache",
        "EARTHGREP_SCOPES": 1,
        "EARTHGREP_SCOPES_DIR": tmp_path / f"scopes-{index_dir.name}",
        "EARTHGREP_ALLOW_NO_TOKEN": 1,
        "EARTHGREP_WORKERS": 1,
        "EARTHGREP_MIRROR_MIN_FREE_GB": 0,
        "EARTHGREP_MIRROR_DIR": tmp_path / f"mirror-{index_dir.name}",
    }
    for k, v in (base | env).items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.delenv("SEARCH_INTERNAL_TOKEN", raising=False)
    monkeypatch.delenv("EARTHGREP_STORE", raising=False)
    monkeypatch.delenv("EARTHGREP_COLD_FROM_S3", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    return TestClient(app)


def body(**kw):
    q = np.random.default_rng(7).normal(size=64).tolist()
    return {"vector": q, "scan_rule": "base", "return_cells": True, "merge_m": 0, "k_sites": 500} | kw


def layers(tmp_path, index_writer):
    """The store (every region), a full local copy, a local copy without the cold region's .bin, and a 320 m layer
    (all regions on disk: where a cold region's extent comes from)."""
    index_writer(tmp_path / "store" / "index", cells=CELLS)
    index_writer(tmp_path / "full", cells=CELLS)
    index_writer(tmp_path / "hot", cells=CELLS)
    (tmp_path / "hot" / BUILD / "CA-BB.bin").unlink()
    (tmp_path / "hot" / BUILD / "CA-BB.offsets").unlink()  # the sync may leave the offsets in S3 too
    for d in ("full", "hot"):
        index_writer(tmp_path / d, cells=CELLS, layer="l320-2024")


def search_all(c, **kw):
    r = c.post("/v1/search", json=body(regions=["ALL"]) | kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_cold_region_read_from_s3(monkeypatch, tmp_path, index_writer, loaded):
    layers(tmp_path, index_writer)
    with client(monkeypatch, tmp_path, tmp_path / "full") as c:
        loaded(c)
        want = search_all(c)
        want_v1 = c.post("/v1/search", json={"vector": body()["vector"], "regions": ["ALL"], "k_sites": 50}).json()
    assert want["stats"]["cells_in_scope"] == 4500
    assert "cold_regions" not in c.get("/health").json()

    with client(monkeypatch, tmp_path, tmp_path / "hot", EARTHGREP_STORE=tmp_path / "store") as c:
        h = loaded(c)
        assert h["cold_regions"] == {"l40-2024": 1}
        assert h["mirror"]["used_bytes"] == 0
        hot = c.post("/v1/search", json=body(regions=["US"])).json()
        assert hot["stats"]["s3_bytes"] == 0
        assert hot["stats"]["cold_regions"] == []
        got = search_all(c)
        st = got["stats"]
        assert st["cold_regions"] == ["CA-BB"]
        assert st["s3_bytes"] > 0
        assert st["cells_in_scope"] == 4500
        assert got["sites"] == want["sites"]
        again = search_all(c)
        assert again["stats"]["s3_bytes"] == 0  # on disk now
        v1 = c.post("/v1/search", json={"vector": body()["vector"], "regions": ["ALL"], "k_sites": 50}).json()
        assert v1["sites"] == want_v1["sites"]
        ca = search_all(c, regions=["CA"])
        assert ca["stats"]["regions"] == ["CA-BB"]
        assert {s["region"] for s in ca["sites"]} == {"CA-BB"}


def test_cold_region_without_a_store_is_left_out(monkeypatch, tmp_path, index_writer, loaded):
    layers(tmp_path, index_writer)
    with client(monkeypatch, tmp_path, tmp_path / "hot") as c:
        loaded(c)
        got = search_all(c)
    assert got["stats"]["regions"] == ["US-AA"]
    assert got["stats"]["cells_in_scope"] == 3000


def test_force_cold_from_s3(monkeypatch, tmp_path, index_writer, loaded):
    layers(tmp_path, index_writer)
    with client(monkeypatch, tmp_path, tmp_path / "full", EARTHGREP_STORE=tmp_path / "store") as c:
        loaded(c)
        want = search_all(c)
    assert want["stats"]["cold_regions"] == []
    env = {"EARTHGREP_STORE": tmp_path / "store", "EARTHGREP_COLD_FROM_S3": 1}
    with client(monkeypatch, tmp_path, tmp_path / "full", **env) as c:
        h = loaded(c)
        assert h["cold_regions"] == {"l40-2024": 1}  # l320 stays on disk
        got = search_all(c)
    assert got["stats"]["cold_regions"] == ["CA-BB"]
    assert got["stats"]["s3_bytes"] > 0
    assert got["sites"] == want["sites"]


def test_polygon_scope_on_a_cold_region(monkeypatch, tmp_path, index_writer, loaded):
    layers(tmp_path, index_writer)
    with client(monkeypatch, tmp_path, tmp_path / "full") as c:
        loaded(c)
        info = c.post("/v1/scopes", json={"geometry": BOX_CA}).json()
        want = c.post("/v1/search", json=body(scope_id=info["scope_id"])).json()
    assert (info["cells"], info["regions"]) == (200, ["CA-BB"])

    with client(monkeypatch, tmp_path, tmp_path / "hot", EARTHGREP_STORE=tmp_path / "store") as c:
        loaded(c)
        r = c.post("/v1/scopes", json={"geometry": BOX_CA, "name": "box"})
        assert r.status_code == 200, r.text
        got_info = r.json()
        assert (got_info["cells"], got_info["regions"]) == (200, ["CA-BB"])
        got = c.post("/v1/search", json=body(scope_id=got_info["scope_id"])).json()
        assert got["stats"]["cold_regions"] == ["CA-BB"]
        assert got["sites"] == want["sites"]
        sample = c.post("/v1/sample", json={"scope_id": got_info["scope_id"], "n": 50, "seed": 1})
        assert sample.status_code == 200, sample.text
        assert len(sample.json()["cells"]) == 50


def test_restart_keeps_the_cold_copy(monkeypatch, tmp_path, index_writer, loaded):
    layers(tmp_path, index_writer)
    for _ in range(2):
        with client(monkeypatch, tmp_path, tmp_path / "hot", EARTHGREP_STORE=tmp_path / "store") as c:
            loaded(c)
            used = c.get("/health").json()["mirror"]["used_bytes"]
            search_all(c)
    assert used > 0  # the second start found the first one's pages


def test_force_cold_without_a_store_serves_from_disk_and_says_why(monkeypatch, tmp_path, index_writer, loaded):
    layers(tmp_path, index_writer)
    with client(monkeypatch, tmp_path, tmp_path / "full", EARTHGREP_COLD_FROM_S3=1) as c:
        loaded(c)
        h = c.get("/health").json()
        assert "cold_regions" not in h
        assert h["cold"]["from_s3"] is True
        assert "no S3 store" in h["cold"]["errors"]["l40-2024"]
        got = c.post("/v1/search", json=body(regions=["CA-BB"])).json()
    assert got["stats"]["cold_regions"] == []
    assert got["stats"]["cells_in_scope"] == 1500


def test_a_sample_of_a_cold_region_fetches_only_its_rows(monkeypatch, tmp_path, index_writer, loaded):
    """LR's background sample touches most clusters of a big region: only the sampled rows' pages are fetched
    (whole clusters read ~65 GB for Quebec and hit the fetch cap)."""
    cells = {"US-AA": 3000, "CA-BB": 60_000}
    index_writer(tmp_path / "store" / "index", cells=cells)
    index_writer(tmp_path / "full", cells=cells)
    index_writer(tmp_path / "hot", cells=cells)
    (tmp_path / "hot" / BUILD / "CA-BB.bin").unlink()
    req = {"regions": ["CA-BB"], "n": 6, "seed": 5, "return_vectors": True}  # rows > 256 KiB apart (max_gap)
    with client(monkeypatch, tmp_path, tmp_path / "full") as c:
        loaded(c)
        want = c.post("/v1/sample", json=req).json()
    with client(monkeypatch, tmp_path, tmp_path / "hot", EARTHGREP_STORE=tmp_path / "store") as c:
        loaded(c)
        got = c.post("/v1/sample", json=req)
        assert got.status_code == 200, got.text
        used = c.get("/health").json()["mirror"]["used_bytes"]
    assert got.json()["cells"] == want["cells"]
    size = (tmp_path / "store" / "index" / BUILD / "CA-BB.bin").stat().st_size
    assert 0 < used < size / 3
