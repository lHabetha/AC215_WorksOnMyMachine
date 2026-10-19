from fastapi.testclient import TestClient

import earthgrep_api.app as api

client = TestClient(api.app)


def test_health_reports_downstream_down(monkeypatch):
    monkeypatch.setattr(api, "DEPS", {"search": "http://127.0.0.1:9", "index": "http://127.0.0.1:9"})
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["deps"] == {"search": "down", "index": "down"}


def test_search_returns_503_when_search_unreachable(monkeypatch):
    monkeypatch.setattr(api, "DEPS", {"search": "http://127.0.0.1:9", "index": "http://127.0.0.1:9"})
    r = client.post("/search", json={"seeds": [{"lat": 35.38, "lon": -120.06}]})
    assert r.status_code == 503


def test_openapi_lists_search():
    assert "/search" in client.get("/openapi.json").json()["paths"]
