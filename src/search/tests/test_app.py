import numpy as np
import pytest
from fastapi.testclient import TestClient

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
    assert h == {
        "status": "ok",
        "component": "search",
        "layer": "l40-2024",
        "loaded": True,
        "build_id": "test-k16-build",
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
        {"k_sites": 101},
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
