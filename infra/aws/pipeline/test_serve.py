"""Unit tests of the serverless model endpoint (serve/handler.py), no AWS: uv run pytest infra/aws/pipeline"""

from __future__ import annotations

import base64
import io
import json
import sys
import tarfile
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "serve"))

import handler


def model_tar(k: int = 16, seed: int = 0) -> tuple[bytes, np.ndarray]:
    """A model.tar.gz as train.py writes it (SageMaker packs $SM_MODEL_DIR)."""
    c = np.random.default_rng(seed).normal(size=(k, 64))
    c = (c / np.linalg.norm(c, axis=1, keepdims=True)).astype(np.float32)
    npy = io.BytesIO()
    np.save(npy, c)
    meta = json.dumps({"year": 2025, "region": "NL", "level_m": 40, "objective": 0.98, "training_job": "job-1"})
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in (("centroids.npy", npy.getvalue()), ("model.json", meta.encode())):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue(), c


def model(k: int = 16) -> tuple[dict, np.ndarray]:
    raw, c = model_tar(k)
    rows, meta = handler.model_from_tar(raw)
    return {"centroids": rows, "info": {"version": 3, "k": len(rows), "year": meta["year"]}}, c


def get(query: dict | None = None) -> dict:
    return {"requestContext": {"http": {"method": "GET"}}, "queryStringParameters": query}


def post(body: object, b64: bool = False) -> dict:
    raw = json.dumps(body)
    if b64:
        raw = base64.b64encode(raw.encode()).decode()
    return {"requestContext": {"http": {"method": "POST"}}, "body": raw, "isBase64Encoded": b64}


def test_npy_and_tar_round_trip():
    raw, c = model_tar(k=8)
    rows, meta = handler.model_from_tar(raw)
    assert len(rows) == 8
    assert len(rows[0]) == 64
    assert np.allclose(np.array(rows, np.float32), c)
    assert meta["region"] == "NL"


def test_npy_rejects_other_layouts():
    buf = io.BytesIO()
    np.save(buf, np.zeros((2, 64), np.float64))
    with pytest.raises(ValueError, match="unsupported"):
        handler.parse_npy(buf.getvalue())
    with pytest.raises(ValueError, match=r"not an \.npy"):
        handler.parse_npy(b"hello")


def test_nearest_matches_numpy():
    m, c = model(k=64)
    v = np.random.default_rng(1).normal(size=64)
    v /= np.linalg.norm(v)
    got = handler.nearest(v.tolist(), m["centroids"], 3)
    want = np.argsort(-(c @ v))[:3]
    assert [g["cluster"] for g in got] == want.tolist()
    assert got[0]["cosine"] == pytest.approx(float(c[want[0]] @ v), abs=1e-4)


def test_post_vector_finds_its_own_centroid():
    m, c = model()
    out = handler.handle(post({"vector": (c[5] * 3).tolist(), "top": 2}), m)  # length does not matter
    body = json.loads(out["body"])
    assert out["statusCode"] == 200
    assert body["results"][0]["nearest"][0] == {"cluster": 5, "cosine": 1.0}
    assert len(body["results"][0]["nearest"]) == 2
    assert body["model_version"] == 3


def test_post_many_vectors_and_base64():
    m, c = model()
    out = handler.handle(post({"vectors": [c[1].tolist(), c[2].tolist()], "top": 1}, b64=True), m)
    body = json.loads(out["body"])
    assert [r["nearest"][0]["cluster"] for r in body["results"]] == [1, 2]


def test_post_int8_is_dequantised_like_the_readme():
    m, c = model()
    q = np.clip(np.round(np.sign(c[7]) * np.sqrt(np.abs(c[7])) * 127.5), -127, 127).astype(int)
    out = handler.handle(post({"int8": q.tolist()}), m)
    assert json.loads(out["body"])["results"][0]["nearest"][0]["cluster"] == 7
    assert handler.dequantise([127, -64, 0]) == pytest.approx([(127 / 127.5) ** 2, -((64 / 127.5) ** 2), 0.0])


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ({}, "send"),
        ({"vector": [1.0] * 63}, "64 numbers"),
        ({"vector": [0.0] * 64}, "zero length"),
        ({"vector": [1.0] * 64, "top": 11}, "top"),
        ({"vectors": []}, "1..100"),
        ({"int8": [-128] * 64}, "masked"),
        ({"int8": [1.5] * 64}, "integers"),
        ([1, 2], "JSON object"),
    ],
)
def test_bad_requests_get_400(body: object, msg: str):
    m, _ = model()
    out = handler.handle(post(body), m)
    assert out["statusCode"] == 400
    assert msg in json.loads(out["body"])["error"]


def test_get_info_and_cluster():
    m, c = model()
    assert json.loads(handler.handle(get(), m)["body"])["k"] == 16
    body = json.loads(handler.handle(get({"cluster": "4"}), m)["body"])
    assert body["cluster"] == 4
    assert np.allclose(body["vector"], c[4], atol=1e-6)
    assert handler.handle(get({"cluster": "99"}), m)["statusCode"] == 404
    assert handler.handle(get({"cluster": "x"}), m)["statusCode"] == 400
    assert handler.handle({"requestContext": {"http": {"method": "PUT"}}}, m)["statusCode"] == 405


class FakeBody:
    def __init__(self, data: bytes):
        self.data = data

    def read(self):
        return self.data


def fake_boto3(objects: dict, packages: list) -> types.ModuleType:
    class SM:
        def list_model_packages(self, **kw):
            assert kw["ModelApprovalStatus"] == "Approved"
            assert kw["SortOrder"] == "Descending"
            return {"ModelPackageSummaryList": packages}

        def describe_model_package(self, ModelPackageName):
            return {
                "ModelPackageArn": ModelPackageName,
                "ModelPackageVersion": 2,
                "ModelApprovalStatus": "Approved",
                "CreationTime": "2026-11-11",
                "InferenceSpecification": {"Containers": [{"ModelDataUrl": "s3://b/models/job-1/output/model.tar.gz"}]},
                "ModelMetrics": {"ModelQuality": {"Statistics": {"S3Uri": "s3://b/run/evaluation.json"}}},
            }

    class S3:
        def get_object(self, Bucket, Key):
            return {"Body": FakeBody(objects[f"{Bucket}/{Key}"])}

    mod = types.ModuleType("boto3")
    mod.client = lambda name: SM() if name == "sagemaker" else S3()  # type: ignore[attr-defined]
    return mod


def test_lambda_handler_loads_the_newest_approved_model(monkeypatch: pytest.MonkeyPatch):
    raw, c = model_tar()
    objects = {"b/models/job-1/output/model.tar.gz": raw, "b/run/evaluation.json": b'{"mean_cosine": 0.9815}'}
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3(objects, [{"ModelPackageArn": "arn:pkg/2"}]))
    monkeypatch.setattr(handler, "_model", None)
    info = json.loads(handler.lambda_handler(get(), None)["body"])
    assert info["version"] == 2
    assert info["k"] == 16
    assert info["heldout_mean_cosine"] == 0.9815
    assert info["model_data"] == "s3://b/models/job-1/output/model.tar.gz"
    out = json.loads(handler.lambda_handler(post({"vector": c[9].tolist()}), None)["body"])
    assert out["results"][0]["nearest"][0]["cluster"] == 9


def test_lambda_handler_without_a_model_answers_503(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3({}, []))
    monkeypatch.setattr(handler, "_model", None)
    assert handler.lambda_handler(get(), None)["statusCode"] == 503
