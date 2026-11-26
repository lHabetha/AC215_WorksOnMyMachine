"""GET /api/v1/ops/status: who may read it, what it shows, redaction, and the S3 reader."""

import hashlib
import io
import json
from datetime import UTC, datetime

import fakeredis
import pytest
from fastapi.testclient import TestClient

from earthgrep_api import ops_status as ops
from earthgrep_api.app import create_app
from earthgrep_api.settings import ApiSettings

from .test_app import HASH, H, login

TOKEN = "t0ps3cret-ops-token"
URL = "/api/v1/ops/status"


class FakeSource:
    def __init__(self, fail: bool = False) -> None:
        self.calls, self.fail = 0, fail

    def collect(self) -> dict:
        self.calls += 1
        if self.fail:
            raise PermissionError("AccessDenied")
        return {"ops": [{"step": "20261126-01-deploy-dev", "state": "done", "tail": ["ok"]}], "recluster": {}}


def make(tmp_path, accounts, source, **kw):
    settings = ApiSettings(_env_file=None, app_password_hash=HASH, session_secret="s", frontend_dist=tmp_path / "d",
                           **kw)  # fmt: skip
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None, accounts=accounts,
                     ops_source=source)  # fmt: skip
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def on(tmp_path, accounts):
    src = FakeSource()
    sha = hashlib.sha256(TOKEN.encode()).hexdigest()
    with make(tmp_path, accounts, src, ops_status_bucket="ops-bucket", ops_token_sha256=sha) as client:
        yield client, src


def test_token_reads_and_is_cached(on):
    client, src = on
    r = client.get(URL, headers={"X-Ops-Token": TOKEN})
    assert r.status_code == 200, r.text
    assert r.json()["runners"]["ops"][0]["state"] == "done"
    assert client.get(URL, headers={"X-Ops-Token": TOKEN}).status_code == 200
    assert src.calls == 1  # second answer from the 20 s cache


def test_wrong_or_no_token_looks_like_no_endpoint(on):
    client, src = on
    for headers in ({"X-Ops-Token": "nope"}, {}):
        r = client.get(URL, headers=headers)
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "not_found"
    assert src.calls == 0


def test_admin_session_reads(on):
    client, _ = on
    assert login(client).status_code in (200, 204)
    assert client.get(URL, headers=H).status_code == 200


def test_get_only(on):
    client, _ = on
    assert client.post(URL, headers={"X-Ops-Token": TOKEN}).status_code in (404, 405)


def test_no_bucket_no_endpoint(tmp_path, accounts):
    sha = hashlib.sha256(TOKEN.encode()).hexdigest()
    with make(tmp_path, accounts, None, ops_token_sha256=sha) as client:  # app.earthgrep.com: no bucket set
        assert client.get(URL, headers={"X-Ops-Token": TOKEN}).status_code == 404


def test_source_error_is_503(tmp_path, accounts):
    sha = hashlib.sha256(TOKEN.encode()).hexdigest()
    with make(tmp_path, accounts, FakeSource(fail=True), ops_status_bucket="b", ops_token_sha256=sha) as client:
        r = client.get(URL, headers={"X-Ops-Token": TOKEN})
        assert r.status_code == 503
        assert "PermissionError" in r.json()["error"]["message"]


@pytest.mark.parametrize(
    ("line", "gone"),
    [
        ("key sk-ant-api03-abcdefghijklmnop", "abcdefghijklmnop"),
        ("DATABASE_URL=postgresql://earthgrep_dev:hunter2pass@10.40.1.11:5432/earthgrep_dev", "hunter2pass"),
        ("export ANTHROPIC_API_KEY=xyz123secret", "xyz123secret"),
        ("password: s3cr3t!", "s3cr3t!"),
        ("Authorization: Bearer abcdefabcdef", "abcdefabcdef"),
        ("creds AKIAABCDEFGHIJKLMNOP", "AKIAABCDEFGHIJKLMNOP"),
        ("blob " + "Ab3+" * 20, "Ab3+Ab3+Ab3+Ab3+"),
        ("my key eg_live_0123456789abcdef", "0123456789abcdef"),
    ],
)
def test_redact(line, gone):
    assert gone not in ops.redact(line)


def test_redact_keeps_git_shas_and_trims():
    sha = "4fb37804956ba99b01e12f1a3726bec6f2b1c7be"
    assert sha in ops.redact(f"dev <- {sha} Kubernetes")
    assert len(ops.redact("x" * 1000)) <= ops.LINE_CHARS


class FakeS3:
    """list_objects_v2 paginator + get_object (with Range) over a dict of (bucket, key) -> bytes."""

    def __init__(self, objects: dict[tuple[str, str], bytes]) -> None:
        self.objects = objects
        self.when = datetime(2026, 11, 26, 3, 0, tzinfo=UTC)

    def get_paginator(self, _name):
        outer = self

        class P:
            def paginate(self, Bucket, Prefix):
                keys = sorted(k for b, k in outer.objects if b == Bucket and k.startswith(Prefix))
                yield {"Contents": [{"Key": k, "LastModified": outer.when} for k in keys]}

        return P()

    def get_object(self, Bucket, Key, Range=None):
        data = self.objects[(Bucket, Key)]
        if Range:
            data = data[-int(Range.removeprefix("bytes=-")) :]
        return {"Body": io.BytesIO(data)}


def test_s3_source_reads_both_runners():
    step = {"step": "01-k8s", "state": "running", "command": "deploy k8s-install", "commit": "4fb3780495", "rc": -1,
            "tail": ["token: abc123", "installing k3s"]}  # fmt: skip
    log = "\n".join(f"line {i}" for i in range(100)) + "\nREDIS_URL=redis://:pw123@10.40.1.11:6379/1\n"
    s3 = FakeS3(
        {
            ("ops", "status/ops/01-k8s.json"): json.dumps(step).encode(),
            ("ops", "status/ops/broken.json"): b"{not json",
            ("data", "history/recluster/logs/10-index.log"): log.encode(),
            ("data", "history/recluster/index/us/DONE"): b"",
            ("data", "history/recluster/supp/FAILED"): b"oom",
            ("data", "history/recluster/index/us/part-0.npy"): b"x",
        }
    )
    got = ops.S3OpsSource("ops", "data", "us-west-2", client=s3).collect()
    (s,) = got["ops"]
    assert s["state"] == "running"
    assert s["tail"] == ["token: ***", "installing k3s"]
    (r,) = got["recluster"]["steps"]
    assert r["step"] == "10-index"
    assert len(r["tail"]) == ops.TAIL_LINES
    assert "pw123" not in " ".join(r["tail"])
    assert got["recluster"]["markers"] == [
        {"path": "index/us/DONE", "state": "done", "updated": "2026-11-26T03:00:00Z"},
        {"path": "supp/FAILED", "state": "failed", "updated": "2026-11-26T03:00:00Z"},
    ]


def test_default_source_from_settings():
    s = ApiSettings(_env_file=None, ops_status_bucket="ops-b", store="s3://data-b")
    src = ops.default_source(s)
    assert isinstance(src, ops.S3OpsSource)
    assert (src.ops, src.data) == ("ops-b", "data-b")
    assert ops.default_source(ApiSettings(_env_file=None)) is None
