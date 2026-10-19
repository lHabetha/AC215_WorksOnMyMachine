from fastapi.testclient import TestClient

from earthgrep_agents.app import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["component"] == "agents"


def test_roles_not_implemented_yet():
    for path in ("/plan", "/check-seeds", "/verify"):
        assert client.post(path).status_code == 501
