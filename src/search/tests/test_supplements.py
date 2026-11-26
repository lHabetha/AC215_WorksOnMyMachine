"""Supplement builds (recluster of 26 Nov 2026, docs/hot-cold-tiers.md): an older year's layer read from S3 is the
live build plus a supplement build with the same centroids that adds new regions (history/recluster/supp/index/).
The joined layer gives the same answers as one local build of all regions; a supplement with other centroids is left
out; a supplement that appears later is joined without losing what the mirror already holds."""

import json
import shutil

import numpy as np
from fastapi.testclient import TestClient

from earthgrep_search.app import app
from earthgrep_search.remote import LocalStore, Mirror, layer_sources

LAYER = "l40-2017"
LIVE = {"US-AA": 3000, "US-BB": 1500}
SUPP_BUILD = "test-k16-supp"


def supplement(root, index_writer, seed=2, region="EE", n=800, layer=LAYER):
    """root/<LAYER>/<SUPP_BUILD>/ with one region; `seed` = the live build's seed gives the same centroids. The
    region is written third, so its rows lie above the live regions' (distinct cell ids)."""
    index_writer(root / "tmp", cells={"US-AA": 1, "US-BB": 1, region: n}, seed=seed, layer=layer)
    src = root / "tmp" / layer / "test-k16-build"
    dst = root / layer / SUPP_BUILD
    dst.mkdir(parents=True)
    for name in ("centroids.f32", f"{region}.bin", f"{region}.offsets"):
        shutil.copy(src / name, dst / name)
    m = json.loads((src / "manifest.json").read_text())
    m |= {"build_id": SUPP_BUILD, "regions": {region: m["regions"][region]}, "served_regions": [region]}
    (dst / "manifest.json").write_text(json.dumps(m))
    shutil.rmtree(root / "tmp")
    return dst


def full_copy(root, index_writer, supp):
    """One local build of the live regions plus the supplement's (what the joined layer must equal)."""
    build = index_writer(root, cells=LIVE, seed=2, layer=LAYER)
    for f in supp.glob("EE.*"):
        shutil.copy(f, build / f.name)
    m = json.loads((build / "manifest.json").read_text())
    sm = json.loads((supp / "manifest.json").read_text())
    m["regions"] |= sm["regions"]
    m["served_regions"] += sm["served_regions"]
    (build / "manifest.json").write_text(json.dumps(m))


def client(monkeypatch, tmp_path, index_dir, **env):
    base = {
        "EARTHGREP_INDEX_DIR": index_dir,
        "EARTHGREP_CACHE_DIR": tmp_path / "cache",
        "EARTHGREP_ALLOW_NO_TOKEN": 1,
        "EARTHGREP_WORKERS": 1,
        "EARTHGREP_MIRROR_MIN_FREE_GB": 0,
        "EARTHGREP_MIRROR_DIR": tmp_path / f"mirror-{index_dir.name}",
    }
    monkeypatch.delenv("SEARCH_INTERNAL_TOKEN", raising=False)
    monkeypatch.delenv("EARTHGREP_STORE", raising=False)
    monkeypatch.delenv("EARTHGREP_INDEX_PREFIXES", raising=False)
    for k, v in (base | env).items():
        monkeypatch.setenv(k, str(v))
    return TestClient(app)


def query(**kw):
    q = np.random.default_rng(7).normal(size=64).tolist()
    return {"vector": q, "layer": LAYER, "k_sites": 50, "min_cells": 0, "scan_fraction": 0.3} | kw


SCOPES = (["EE"], ["US-AA", "EE"], ["US-BB"])


def test_older_year_joined_with_its_supplement(monkeypatch, tmp_path, index_writer, loaded):
    store = tmp_path / "store"
    index_writer(store / "index", cells=LIVE, seed=2, layer=LAYER)
    supp = supplement(store / "supp" / "index", index_writer)
    index_writer(tmp_path / "index")  # the default layer, l40-2024, on disk
    index_writer(tmp_path / "full")
    full_copy(tmp_path / "full", index_writer, supp)

    with client(monkeypatch, tmp_path, tmp_path / "full") as c:
        loaded(c)
        want = [c.post("/v1/search", json=query(regions=r)).json() for r in SCOPES]
    assert want[0]["stats"]["regions"] == ["EE"]
    assert want[0]["sites"]

    env = {"EARTHGREP_STORE": store, "EARTHGREP_INDEX_PREFIXES": "index supp/index"}
    with client(monkeypatch, tmp_path, tmp_path / "index", **env) as c:
        loaded(c)
        assert LAYER in c.get("/health").json()["remote_layers"]
        for regions, w in zip(SCOPES, want, strict=True):
            r = c.post("/v1/search", json=query(regions=regions))
            assert r.status_code == 200, r.text
            assert r.json()["stats"]["regions"] == w["stats"]["regions"]
            assert r.json()["sites"] == w["sites"]
            assert r.json()["stats"]["s3_requests"] > 0 or regions == ["US-BB"]

    # without the supplement's prefix the layer has no EE (as before the recluster)
    env["EARTHGREP_INDEX_PREFIXES"] = "index"
    with client(monkeypatch, tmp_path, tmp_path / "index", **env) as c:
        loaded(c)
        assert c.post("/v1/search", json=query(regions=["EE"])).status_code == 422
        assert c.post("/v1/search", json=query(regions=["US-AA"])).status_code == 200


def test_supplement_with_other_centroids_is_left_out(tmp_path, index_writer):
    store = tmp_path / "store"
    index_writer(store / "index", cells=LIVE, seed=2, layer=LAYER)
    supplement(store / "supp" / "index", index_writer, seed=5)  # other centroids
    index_writer(store / "index", cells=LIVE, seed=3, layer="l40-2018")
    supplement(store / "supp" / "index", index_writer, seed=3, region="LU", layer="l40-2018")
    got = layer_sources(LocalStore(store), ["index", "supp/index"])
    assert got[LAYER] == [f"index/{LAYER}/test-k16-build"]
    assert got["l40-2018"] == ["index/l40-2018/test-k16-build", f"supp/index/l40-2018/{SUPP_BUILD}"]


def test_supplement_that_appears_later_keeps_the_mirror(tmp_path, index_writer):
    store = tmp_path / "store"
    index_writer(store / "index", cells=LIVE, seed=2, layer=LAYER)
    root = tmp_path / "mirror"
    m = Mirror(LocalStore(store), root, LAYER, "test-k16-build")
    path = m.materialize()
    m.fetch_files({"US-AA.bin": np.arange(4)})
    held = m.cache.stats()["used_bytes"]
    assert held > 0
    assert not (path / "EE.bin").exists()

    supplement(store / "supp" / "index", index_writer)
    extra = layer_sources(LocalStore(store), ["index", "supp/index"])[LAYER][1:]
    m2 = Mirror(LocalStore(store), root, LAYER, "test-k16-build", extra=extra)
    assert m2.cache.stats()["used_bytes"] == held  # the pages fetched before are still there
    assert m2.materialize() == path
    assert (path / "EE.bin").is_file()
    assert "EE" in json.loads((path / "manifest.json").read_text())["regions"]
    m2.fetch_files({"EE.bin": np.arange(2)})
    assert m2.cache.stats()["used_bytes"] > held
    src = (store / "supp" / "index" / LAYER / SUPP_BUILD / "EE.bin").read_bytes()
    assert (path / "EE.bin").read_bytes()[: 2 * 16384] == src[: 2 * 16384]

    # a restart reads .sources.json: the joined files still come from the supplement
    m3 = Mirror(LocalStore(store), root, LAYER, "test-k16-build", extra=extra)
    m3.materialize()
    assert m3.src["EE.bin"] == extra[0]
