from fastapi.testclient import TestClient

from earthgrep_index.app import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["component"] == "index"


def test_knn_validates_and_is_not_implemented_yet():
    assert client.post("/knn", json={"vector": [0.1] * 3}).status_code == 422
    assert client.post("/knn", json={"vector": [0.125] * 64}).status_code == 501


def test_build_cli_parses():
    import pytest

    from earthgrep_index.__main__ import main, parse_args

    assert parse_args(["build", "--year", "2024"]).level == 80
    with pytest.raises(NotImplementedError):
        main(["build", "--year", "2024", "--level", "40"])
