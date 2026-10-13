import numpy as np
from fastapi.testclient import TestClient

from earthgrep.testing import unit
from earthgrep_index import ann
from earthgrep_index.app import create_app
from earthgrep_index.backend import index_dir
from earthgrep_index.layerview import LayerView


def _query() -> list[float]:
    return unit(np.random.default_rng(3).normal(size=64)).tolist()


def test_health_and_knn_exact(settings, layer_dir):
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["deps"] == {"backend": "exact"}
        r = client.post("/knn", json={"vector": _query(), "k": 10})
        assert r.status_code == 200
        body = r.json()
        assert body["exact"] is True
        assert body["level_m"] == 80
        assert len(body["hits"]) == 10
        scores = [h["score"] for h in body["hits"]]
        assert scores == sorted(scores, reverse=True)
        assert all(30 < h["lat"] < 40 for h in body["hits"])


def test_knn_uses_faiss_when_built(settings, layer_dir):
    ann.build(LayerView(layer_dir), index_dir(settings, 2024, 80, settings.index_factory), settings.index_factory)
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["deps"] == {"backend": "faiss"}
        assert client.post("/knn", json={"vector": _query(), "k": 5}).json()["exact"] is False


def test_knn_errors(settings, layer_dir):
    with TestClient(create_app(settings)) as client:
        assert client.post("/knn", json={"vector": [0.1] * 3}).status_code == 422
        assert client.post("/knn", json={"vector": _query(), "level_m": 40}).status_code == 400
        assert client.post("/knn", json={"vector": _query(), "year": 2019}).status_code == 400
        assert client.post("/knn", json={"vector": _query(), "bbox": [-121, 35, -120, 36]}).status_code == 501


def test_no_layer_gives_503(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["deps"] == {"backend": "none"}
        assert client.post("/knn", json={"vector": _query()}).status_code == 503


def test_build_cli(settings, layer_dir):
    from earthgrep_index.__main__ import main

    assert main(["build", "--year", "2024", "--level", "80"]) == 0
    assert (index_dir(settings, 2024, 80, settings.index_factory) / "manifest.json").exists()
