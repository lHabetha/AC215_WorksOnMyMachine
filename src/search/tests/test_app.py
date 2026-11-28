import numpy as np
import pytest
from fastapi.testclient import TestClient

from earthgrep.search_v2 import SearchV2Response
from earthgrep_search.app import app

TOKEN = {"X-Internal-Token": "test-token"}


def client_for(monkeypatch, index_dir, tmp_path, **env):
    monkeypatch.setenv("EARTHGREP_INDEX_DIR", str(index_dir))
    monkeypatch.setenv("EARTHGREP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("EARTHGREP_WORKERS", "1")
    monkeypatch.setenv("SEARCH_INTERNAL_TOKEN", "test-token")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return TestClient(app)


@pytest.fixture
def client(monkeypatch, synthetic_index, tmp_path, loaded):
    with client_for(monkeypatch, synthetic_index, tmp_path) as c:
        loaded(c)
        yield c


def query(**kw):
    rng = np.random.default_rng(0)
    return {"vector": rng.normal(size=64).tolist(), "regions": ["US"], "k_sites": 5} | kw


def test_health_loaded(client):
    h = client.get("/health").json()
    mem = h.pop("memory")  # earthgrep_search.memload: RAM and load, for the box-size decision
    assert set(mem) == {"host", "container", "load", "fit_64gb"}
    assert mem["load"]["in_flight"] == 0
    assert h == {
        "status": "ok",
        "component": "search",
        "layer": "l40-2024",
        "loaded": True,
        "build_id": "test-k16-build",
        "layers": ["l40-2024"],
        "remote_layers": [],
        "history": None,
    }


def test_search(client):
    r = client.post("/v1/search", json=query(), headers=TOKEN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert 1 <= len(body["sites"]) <= 5
    sims = [s["similarity"] for s in body["sites"]]
    assert sims == sorted(sims, reverse=True)
    st = body["stats"]
    assert st["mode"] == "exact"  # 4,500 cells < the 655,360 floor
    assert st["regions"] == ["US-AA", "US-BB"]
    assert st["cells_scanned"] == 4500
    assert {s["region"] for s in body["sites"]} <= {"US-AA", "US-BB"}


def test_search_cluster_mode_and_one_region(client):
    r = client.post("/v1/search", json=query(regions=["US-BB"], min_cells=0, scan_fraction=0.01), headers=TOKEN)
    st = r.json()["stats"]
    assert st["mode"] == "clusters"
    assert st["regions"] == ["US-BB"]
    assert 15 <= st["cells_scanned"] < 1500


def test_token_required(client):
    assert client.post("/v1/search", json=query()).status_code == 401
    assert client.post("/v1/search", json=query(), headers={"X-Internal-Token": "nope"}).status_code == 401
    assert client.post("/v1/vectors", json={"points": []}).status_code == 401


@pytest.mark.parametrize(
    "bad",
    [
        {"vector": [0.0] * 64},
        {"vector": [1.0] * 63},
        {"regions": ["US-XX"]},
        {"regions": ["US-NONE"]},
        {"k_sites": 501},  # up to 500 since v2 (P07)
        {"layer": "l10-2024"},
        {"scan_fraction": 0},
    ],
)
def test_search_rejects_bad_input(client, bad):
    assert client.post("/v1/search", json=query(**bad), headers=TOKEN).status_code == 422


def test_vectors_validation(client):
    assert client.post("/v1/vectors", json={}, headers=TOKEN).status_code == 422
    line = {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}
    r = client.post("/v1/vectors", json={"polygons": [{"id": 1, "geometry": line}]}, headers=TOKEN)
    assert r.status_code == 422
    r = client.post("/v1/vectors", json={"points": [{"id": 1, "lon": 0, "lat": 0}] * 501}, headers=TOKEN)
    assert r.status_code == 422
    r = client.post("/v1/vectors", json={"points": [{"id": 1, "lon": 0, "lat": 0}], "max_cells_per_polygon": 26})
    assert r.status_code in (401, 422)


def test_loading_until_index_appears(monkeypatch, tmp_path):
    with client_for(monkeypatch, tmp_path / "not-yet", tmp_path) as c:
        h = c.get("/health").json()
        assert h["status"] == "loading"
        assert h["loaded"] is False
        assert h["build_id"] is None
        assert c.post("/v1/search", json=query(), headers=TOKEN).status_code == 503


def test_empty_token_refuses_unless_allowed(monkeypatch, synthetic_index, tmp_path, loaded):
    with client_for(monkeypatch, synthetic_index, tmp_path, SEARCH_INTERNAL_TOKEN="") as c:
        loaded(c)
        assert c.post("/v1/search", json=query(), headers=TOKEN).status_code == 401
    with client_for(
        monkeypatch, synthetic_index, tmp_path, SEARCH_INTERNAL_TOKEN="", EARTHGREP_ALLOW_NO_TOKEN="1"
    ) as c:
        loaded(c)
        assert c.post("/v1/search", json=query()).status_code == 200


def test_old_stub_still_501(client):
    assert client.post("/search", json={"seeds": [{"lat": 35.38, "lon": -120.06}]}).status_code == 501


def test_other_layers_local_and_remote(monkeypatch, tmp_path, index_writer, loaded):
    """A second local layer is served from disk; a layer only in the store is fetched on first use, then cached."""
    index_writer(tmp_path / "index")
    index_writer(tmp_path / "index", layer="l320-2025", seed=1)
    index_writer(tmp_path / "store" / "index", layer="l40-2017", seed=2)
    env = {"EARTHGREP_STORE": str(tmp_path / "store")}
    with client_for(monkeypatch, tmp_path / "index", tmp_path, **env) as c:
        loaded(c)
        h = c.get("/health").json()
        assert h["layers"] == ["l320-2025", "l40-2024"]
        assert h["remote_layers"] == ["l40-2017"]

        local = c.post("/v1/search", json=query(layer="l320-2025"), headers=TOKEN).json()["stats"]
        assert (local["layer"], local["s3_requests"]) == ("l320-2025", 0)

        q = query(layer="l40-2017", regions=["US-AA"], min_cells=0, scan_fraction=0.2)
        first = c.post("/v1/search", json=q, headers=TOKEN).json()
        assert first["stats"]["s3_requests"] > 0
        assert (
            0 < first["stats"]["s3_bytes"] < (tmp_path / "store/index/l40-2017/test-k16-build/US-AA.bin").stat().st_size
        )
        again = c.post("/v1/search", json=q, headers=TOKEN).json()
        assert again["stats"]["s3_requests"] == 0
        assert again["sites"] == first["sites"]

        r = c.post("/v1/search", json=query(layer="l40-2019"), headers=TOKEN)
        assert r.status_code == 422
        assert "l40-2017" in r.text


def test_v2_search_scan_rule_and_best_cells(client):
    """P16/P17: scan_rule over the scope (4,500 cells < n: scanned in full), up to 500 places, best <= 10 cells."""
    body = query(scan_rule="base", k_sites=500, return_cells=True, merge_m=40)
    r = client.post("/v1/search", json=body, headers=TOKEN)
    assert r.status_code == 200, r.text
    body = SearchV2Response.model_validate(r.json())
    st = body.stats
    assert (st.scan_rule, st.cells_in_scope, st.cells_scanned, st.mode) == ("base", 4500, 4500, "exact")
    assert 5 < len(body.sites) <= 500  # 40 m: only edge neighbours merge
    for s in body.sites:
        assert s.cells
        assert len(s.cells) <= 10
        assert s.cells[0].score == s.similarity
        assert s.cells[0].vector is None
    r = client.post("/v1/search", json=query(scan_rule="lr", cell_vectors=True, regions=["US-BB"]), headers=TOKEN)
    assert r.status_code == 200, r.text
    assert len(r.json()["sites"][0]["cells"][0]["vector"]) == 64
    assert r.json()["stats"]["cells_in_scope"] == 1500


def test_v2_scan_rule_uses_the_services_n(monkeypatch, synthetic_index, tmp_path, loaded):
    with client_for(monkeypatch, synthetic_index, tmp_path, EARTHGREP_SCAN_N_CELLS="300") as c:
        loaded(c)
        st = c.post("/v1/search", json=query(scan_rule="base"), headers=TOKEN).json()["stats"]
        assert st["mode"] == "clusters"
        assert 300 <= st["cells_scanned"] < 4500
        st = c.post("/v1/search", json=query(scan_rule="lr"), headers=TOKEN).json()["stats"]
        assert 300 <= st["cells_scanned"] < 4500  # 4 % of 4,500 < n


def test_v2_endpoints_answer_501_until_built(client):
    """Contract P07: the models are fixed, the work is agents 3 and 4's. The MS2 body is unchanged."""
    assert client.post("/v1/search", json=query(scope_id="sc1"), headers=TOKEN).status_code == 501
    assert "cells" not in client.post("/v1/search", json=query(), headers=TOKEN).json()["sites"][0]
    assert client.post("/v1/search", json=query(k_sites=500), headers=TOKEN).status_code == 200
    assert client.post("/v1/search", json=query(k_sites=501), headers=TOKEN).status_code == 422
    poly = {"type": "Polygon", "coordinates": [[[-71, 42], [-70.9, 42], [-70.9, 42.1], [-71, 42]]]}
    assert client.post("/v1/scopes", json={"geometry": poly}, headers=TOKEN).status_code == 501
    assert client.get("/v1/scopes/sc1", headers=TOKEN).status_code == 501
    assert client.post("/v1/sample", json={"scope_id": "sc1"}, headers=TOKEN).status_code == 501


def test_v2_sample(client):
    """P18: seeded random cells of the scope, kept on the box for LR."""
    body = {"regions": ["US-BB"], "n": 50, "seed": 1, "return_vectors": True}
    a = client.post("/v1/sample", json=body, headers=TOKEN).json()
    b = client.post("/v1/sample", json=body, headers=TOKEN).json()
    assert a["cells"] == b["cells"]
    assert len(a["cells"]) == 50
    assert a["cells_in_scope"] == 1500
    assert len(a["cells"][0]["vector"]) == 64
    st = client.app.state.search
    assert st.cells.get("l40-2024", np.array([c["cell_id"] for c in a["cells"]], np.uint64))[1].all()
    near = [a["cells"][0]["lon"], a["cells"][0]["lat"]]
    c = client.post("/v1/sample", json=body | {"exclude": [near], "return_vectors": False}, headers=TOKEN).json()
    assert len(c["cells"]) < 50
    assert "vector" not in c["cells"][0] or c["cells"][0]["vector"] is None
    assert client.post("/v1/sample", json={"regions": ["DE"]}, headers=TOKEN).status_code == 422
    lr = {"anchor": [0.1] * 64, "places": [{"cell_ids": [1, 2], "y": 1, "weight": 1}], "scope_id": "sc1"}
    assert client.post("/v1/lr", json=lr, headers=TOKEN).status_code == 501
    assert client.post("/v1/lr", json=lr, headers={}).status_code == 401


def test_v1_search_accepts_more_than_60_regions():
    from earthgrep_search.app import V1SearchRequest

    req = V1SearchRequest(vector=[1.0] + [0.0] * 63, regions=[f"R{i}" for i in range(600)])
    assert len(req.regions) == 600
