from fastapi.testclient import TestClient

from earthgrep_search.app import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["component"] == "search"


def test_search_requires_seeds_and_is_not_implemented_yet():
    assert client.post("/search", json={"seeds": []}).status_code == 422
    assert client.post("/search", json={"seeds": [{"lat": 35.38, "lon": -120.06}]}).status_code == 501
