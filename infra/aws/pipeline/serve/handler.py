"""Serverless model endpoint: the newest approved k-means model of the pipeline, behind a Lambda Function URL.

AC215 MS3 item 2 (serverless deployment). AWS Lambda is the equivalent of Cloud Functions. The function serves the
model that the SageMaker pipeline registered (infra/aws/pipeline/README.md): it finds the newest Approved version in
the model package group, reads its model.tar.gz (centroids.npy + model.json) from S3 once per cold start, and
answers which of the k clusters ("land types") an AlphaEarth vector is closest to. Toy scale, like the pipeline: the
product's search box never calls it.

Requests (one Function URL, JSON in and out):
  GET  /                      model info: version, k, year, region, training objective, held-out mean cosine
  GET  /?cluster=17           that centroid's 64 numbers (handy as an example input)
  POST / {"vector": [64 floats]}        nearest clusters of one vector (normalised here)
  POST / {"int8": [64 ints]}            the same for a raw AEF value (de-quantised as in the dataset README)
  POST / {"vectors": [[...], ...]}      up to 100 vectors; "top": 1-10 clusters per vector (default 3)

Pure Python plus boto3 (in the Lambda runtime): 4,096 x 64 is about 1 MB and a dot product per centroid takes about
20 ms, so numpy is not worth a layer.
"""

from __future__ import annotations

import ast
import heapq
import io
import json
import math
import os
import struct
import tarfile
import time
from array import array
from typing import Any

DIM = 64
MAX_VECTORS = 100
MAX_TOP = 10
GROUP = os.environ.get("MODEL_PACKAGE_GROUP", "earthgrep-kmeans-nl-40m")

_model: dict[str, Any] | None = None  # cached for the life of the execution environment


# ---- model loading -------------------------------------------------------------------------------------------------


def parse_npy(raw: bytes) -> tuple[tuple[int, ...], array]:
    """A little-endian float32 C-order .npy file (what train.py writes) -> (shape, flat float array)."""
    if raw[:6] != b"\x93NUMPY":
        raise ValueError("not an .npy file")
    major = raw[6]
    if major == 1:
        (hlen,) = struct.unpack("<H", raw[8:10])
        start = 10
    else:
        (hlen,) = struct.unpack("<I", raw[8:12])
        start = 12
    header = ast.literal_eval(raw[start : start + hlen].decode("latin1"))
    if header["descr"] != "<f4" or header["fortran_order"]:
        raise ValueError(f"unsupported .npy layout {header}")
    shape = tuple(header["shape"])
    data = array("f")
    data.frombytes(raw[start + hlen :])
    if len(data) != math.prod(shape):
        raise ValueError(f"size {len(data)} does not match shape {shape}")
    return shape, data


def model_from_tar(raw: bytes) -> tuple[list[list[float]], dict[str, Any]]:
    """model.tar.gz -> (centroids as rows, model.json)."""
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        files = {m.name.lstrip("./"): m for m in tar.getmembers() if m.isfile()}
        cents_f = tar.extractfile(files["centroids.npy"])
        meta_f = tar.extractfile(files["model.json"]) if "model.json" in files else None
        if cents_f is None:
            raise ValueError("centroids.npy is not a file")
        shape, flat = parse_npy(cents_f.read())
        meta = json.loads(meta_f.read()) if meta_f is not None else {}
    k, dim = shape
    if dim != DIM:
        raise ValueError(f"centroids have {dim} columns, expected {DIM}")
    rows = [flat[i * DIM : (i + 1) * DIM].tolist() for i in range(k)]
    return rows, meta


def split_s3(uri: str) -> tuple[str, str]:
    bucket, _, key = uri.removeprefix("s3://").partition("/")
    return bucket, key


def load_model() -> dict[str, Any]:
    """The newest Approved version of the group, read once per execution environment."""
    global _model
    if _model is not None:
        return _model
    import boto3

    t0 = time.time()
    sm = boto3.client("sagemaker")
    s3 = boto3.client("s3")
    pkgs = sm.list_model_packages(
        ModelPackageGroupName=GROUP,
        ModelApprovalStatus="Approved",
        SortBy="CreationTime",
        SortOrder="Descending",
        MaxResults=1,
    )["ModelPackageSummaryList"]
    if not pkgs:
        raise LookupError(f"no Approved model in {GROUP}")
    pkg = sm.describe_model_package(ModelPackageName=pkgs[0]["ModelPackageArn"])
    bucket, key = split_s3(pkg["InferenceSpecification"]["Containers"][0]["ModelDataUrl"])
    cents, meta = model_from_tar(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    evaluation: dict[str, Any] = {}
    stats_uri = pkg.get("ModelMetrics", {}).get("ModelQuality", {}).get("Statistics", {}).get("S3Uri")
    if stats_uri:  # the run's data (incl. evaluation.json) expires after 30 days; the model does not
        try:
            b, k = split_s3(stats_uri)
            evaluation = json.loads(s3.get_object(Bucket=b, Key=k)["Body"].read())
        except Exception:  # info only
            evaluation = {}
    _model = {
        "centroids": cents,
        "info": {
            "model_package_group": GROUP,
            "model_package_arn": pkg["ModelPackageArn"],
            "version": pkg.get("ModelPackageVersion"),
            "approval_status": pkg.get("ModelApprovalStatus"),
            "created": str(pkg.get("CreationTime")),
            "k": len(cents),
            "dim": DIM,
            "year": meta.get("year"),
            "region": meta.get("region"),
            "level_m": meta.get("level_m"),
            "training_objective": meta.get("objective"),
            "training_job": meta.get("training_job"),
            "heldout_mean_cosine": evaluation.get("mean_cosine"),
            "model_data": f"s3://{bucket}/{key}",
            "load_seconds": round(time.time() - t0, 2),
        },
    }
    return _model


# ---- prediction ----------------------------------------------------------------------------------------------------


def dequantise(v: list[int]) -> list[float]:
    """Raw AEF int8 -> float, per the dataset README: ((v / 127.5) ** 2) * sign(v); -128 means masked."""
    if any(x == -128 for x in v):
        raise ValueError("int8 vector is masked (-128)")
    if any(not -127 <= x <= 127 for x in v):
        raise ValueError("int8 values must be in -127..127")
    return [math.copysign((x / 127.5) ** 2, x) if x else 0.0 for x in v]


def unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    if n < 1e-9:
        raise ValueError("vector has zero length")
    return [x / n for x in v]


def nearest(v: list[float], cents: list[list[float]], top: int) -> list[dict[str, Any]]:
    """The `top` centroids with the highest cosine (unit rows, so inner product = cosine)."""
    scores = ((sum(a * b for a, b in zip(v, c)), i) for i, c in enumerate(cents))
    return [{"cluster": i, "cosine": round(s, 4)} for s, i in heapq.nlargest(top, scores)]


def check_vector(v: Any) -> list[float]:
    if not isinstance(v, list) or len(v) != DIM or not all(isinstance(x, (int, float)) for x in v):
        raise ValueError(f"a vector is a list of {DIM} numbers")
    return [float(x) for x in v]


def predict(body: dict[str, Any], cents: list[list[float]]) -> dict[str, Any]:
    top = body.get("top", 3)
    if not isinstance(top, int) or not 1 <= top <= MAX_TOP:
        raise ValueError(f"top must be an integer 1..{MAX_TOP}")
    if "int8" in body:
        raw = body["int8"]
        if not isinstance(raw, list) or len(raw) != DIM or not all(isinstance(x, int) for x in raw):
            raise ValueError(f"int8 is a list of {DIM} integers")
        vectors = [dequantise(raw)]
    elif "vector" in body:
        vectors = [check_vector(body["vector"])]
    elif "vectors" in body:
        vs = body["vectors"]
        if not isinstance(vs, list) or not 1 <= len(vs) <= MAX_VECTORS:
            raise ValueError(f"vectors is a list of 1..{MAX_VECTORS} vectors")
        vectors = [check_vector(v) for v in vs]
    else:
        raise ValueError('send "vector", "vectors" or "int8"')
    return {"results": [{"nearest": nearest(unit(v), cents, top)} for v in vectors]}


# ---- HTTP (Lambda Function URL, payload format 2.0) ------------------------------------------------------------------


def respond(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def handle(event: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    if method == "GET":
        query = event.get("queryStringParameters") or {}
        if "cluster" in query:
            try:
                i = int(query["cluster"])
            except ValueError:
                return respond(400, {"error": "cluster must be an integer"})
            if not 0 <= i < len(model["centroids"]):
                return respond(404, {"error": f"cluster must be in 0..{len(model['centroids']) - 1}"})
            return respond(200, {"cluster": i, "vector": [round(x, 6) for x in model["centroids"][i]]})
        return respond(200, model["info"])
    if method != "POST":
        return respond(405, {"error": "use GET or POST"})
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        import base64

        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError("the body is a JSON object")
        out = predict(body, model["centroids"])
    except (ValueError, json.JSONDecodeError) as e:
        return respond(400, {"error": str(e)})
    out["model_version"] = model["info"]["version"]
    return respond(200, out)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    t0 = time.time()
    try:
        model = load_model()
    except LookupError as e:
        return respond(503, {"error": str(e)})
    out = handle(event, model)
    # one JSON log line per request (CloudWatch Logs, /aws/lambda/<function>), like the services' run logs
    print(json.dumps({"msg": "request", "status": out["statusCode"], "ms": round((time.time() - t0) * 1000, 1)}))
    return out
