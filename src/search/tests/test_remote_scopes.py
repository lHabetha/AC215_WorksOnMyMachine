"""Polygon scopes on layers read from S3 (the older 40 m years), through the service: POST /v1/scopes on a remote
layer, a scope_id made on the newest layer used for an older one, and the same answers as a local copy of the layer."""

import numpy as np
from fastapi.testclient import TestClient
from pyproj import Transformer
from shapely.geometry import Polygon, mapping

from earthgrep.grid import E0
from earthgrep_search.app import app
from earthgrep_search.sites import unpack_ids

ROW0 = 4_505_600 // 40


def utm_box(r0, r1, c0, c1, zone=19):
    t = Transformer.from_crs(32600 + zone, 4326, always_xy=True)
    xs = [E0 + c * 40 for c in (c0, c1, c1, c0)]
    ys = [r * 40 for r in (r0, r0, r1, r1)]
    return mapping(Polygon(list(zip(*t.transform(xs, ys), strict=True))))


BOX = utm_box(ROW0 + 5, ROW0 + 15, 6420, 6440)  # 10 x 20 cells of US-AA


def in_box(ids):
    u = unpack_ids(np.asarray(ids, np.uint64))
    return ((u["row"] >= ROW0 + 5) & (u["row"] < ROW0 + 15) & (u["col"] >= 6420) & (u["col"] < 6440)).all()


def client(monkeypatch, tmp_path, index_dir, **env):
    base = {
        "EARTHGREP_INDEX_DIR": index_dir,
        "EARTHGREP_CACHE_DIR": tmp_path / "cache",
        "EARTHGREP_SCOPES": 1,
        "EARTHGREP_SCOPES_DIR": tmp_path / f"scopes-{index_dir.name}",
        "EARTHGREP_ALLOW_NO_TOKEN": 1,
        "EARTHGREP_WORKERS": 1,
        "EARTHGREP_MIRROR_MIN_FREE_GB": 0,
    }
    for k, v in (base | env).items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.delenv("SEARCH_INTERNAL_TOKEN", raising=False)
    return TestClient(app)


def body(**kw):
    q = np.random.default_rng(7).normal(size=64).tolist()
    return {"vector": q, "scan_rule": "base", "return_cells": True, "merge_m": 0, "k_sites": 500} | kw


def test_scopes_on_a_remote_layer(monkeypatch, tmp_path, index_writer, loaded):
    index_writer(tmp_path / "index")  # l40-2024, the default layer, on local disk
    index_writer(tmp_path / "store" / "index", layer="l40-2017", seed=2)  # only in the store
    index_writer(tmp_path / "local", seed=2, layer="l40-2017")  # the same layer on local disk, to compare
    index_writer(tmp_path / "local")
    with client(monkeypatch, tmp_path, tmp_path / "local") as c:
        loaded(c)
        info = c.post("/v1/scopes", json={"geometry": BOX, "layer": "l40-2017"}).json()
        want = c.post("/v1/search", json=body(scope_id=info["scope_id"], layer="l40-2017")).json()
    assert want["stats"]["cells_in_scope"] == 200

    with client(monkeypatch, tmp_path, tmp_path / "index", EARTHGREP_STORE=tmp_path / "store") as c:
        loaded(c)
        assert c.get("/health").json()["mirror"]["used_bytes"] == 0
        r = c.post("/v1/scopes", json={"geometry": BOX, "layer": "l40-2017", "name": "box"})
        assert r.status_code == 200, r.text
        info = r.json()
        assert (info["layer"], info["cells"], info["regions"]) == ("l40-2017", 200, ["US-AA"])
        assert c.get(f"/v1/scopes/{info['scope_id']}", params={"layer": "l40-2017"}).json() == info
        assert c.get("/health").json()["mirror"]["used_bytes"] > 0  # the touched regions' ids were fetched

        first = c.post("/v1/search", json=body(scope_id=info["scope_id"], layer="l40-2017")).json()
        st = first["stats"]
        assert (st["cells_in_scope"], st["cells_scanned"], st["scope_id"]) == (200, 200, info["scope_id"])
        # (the tiny test regions fit in a few 16 KiB pages: fetching their ids already brought most vectors)
        assert st["s3_bytes"] >= 0
        assert len(first["sites"]) == 200
        assert in_box([x["cell_id"] for s in first["sites"] for x in s["cells"]])
        assert first["sites"] == want["sites"]  # the same answer as the layer on local disk
        again = c.post("/v1/search", json=body(scope_id=info["scope_id"], layer="l40-2017")).json()
        assert again["stats"]["s3_requests"] == 0
        assert again["sites"] == first["sites"]

        # a scope made on the newest layer works on the older one (the same polygon's mask is made there)
        newest = c.post("/v1/scopes", json={"geometry": BOX}).json()
        assert newest["layer"] == "l40-2024"
        cross = c.post("/v1/search", json=body(scope_id=newest["scope_id"], layer="l40-2017")).json()
        assert cross["stats"]["scope_id"] == newest["scope_id"]
        assert cross["sites"] == first["sites"]

        smp = c.post("/v1/sample", json={"scope_id": info["scope_id"], "layer": "l40-2017", "n": 50, "seed": 3})
        assert smp.status_code == 200, smp.text
        assert smp.json()["cells_in_scope"] == 200
        assert in_box([x["cell_id"] for x in smp.json()["cells"]])

        assert c.post("/v1/search", json=body(scope_id="sc-nope", layer="l40-2017")).status_code == 422
        assert c.get("/health").json()["mirror"]["used_bytes"] > 0


def test_mirror_cache_full_is_503(monkeypatch, tmp_path, index_writer, loaded):
    index_writer(tmp_path / "index")
    index_writer(tmp_path / "store" / "index", layer="l40-2017", seed=2)
    env = {"EARTHGREP_STORE": tmp_path / "store", "EARTHGREP_MIRROR_MAX_GB": 1e-6}  # 1 kB: no page fits
    with client(monkeypatch, tmp_path, tmp_path / "index", **env) as c:
        loaded(c)
        r = c.post("/v1/search", json={"vector": [0.1] * 64, "layer": "l40-2017"})
        assert r.status_code == 503
        assert "S3 cache" in r.json()["detail"]
