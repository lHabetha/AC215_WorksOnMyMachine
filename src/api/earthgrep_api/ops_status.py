"""GET /api/v1/ops/status: read-only state of the two job runners on the data box, for cloud threads without AWS keys.

- ops runner (infra/aws/ops/ops-runner.sh): one JSON per step, s3://<ops bucket>/status/ops/<step>.json
- recluster runner (infra/aws/recluster/runner.sh): step logs s3://<data>/history/recluster/logs/<step>.log and the
  DONE / FAILED markers under s3://<data>/history/recluster/

Only GET, only names, states, times and the last log lines, redacted again here (no secrets, no env). Who may read:
a caller with header X-Ops-Token whose SHA-256 is EARTHGREP_OPS_TOKEN_SHA256, or a logged-in admin. Everyone else
gets the same 404 as an unknown endpoint, and so does every caller while EARTHGREP_OPS_STATUS_BUCKET is unset (app)."""

import asyncio
import hashlib
import hmac
import json
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from fastapi import FastAPI, Request

from earthgrep_api.errors import ApiError
from earthgrep_api.session import Caller
from earthgrep_api.settings import ApiSettings

TAIL_LINES = 40
LINE_CHARS = 300
TAIL_BYTES = 16_000  # read only the end of a log
MAX_STEPS = 60
MAX_LIST_PAGES = 5  # recluster markers: at most 5,000 keys listed per request (cached)
CACHE_S = 20.0

_RULES = [
    (re.compile(r"sk-ant-[A-Za-z0-9_-]+"), "sk-ant-***"),
    (re.compile(r"\beg_[A-Za-z0-9_-]{12,}"), "eg_***"),
    (re.compile(r"\b(A[KS]IA[0-9A-Z]{16})\b"), "AWS-KEY-***"),
    (re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]*:[^@\s]+@"), r"\1***@"),
    (re.compile(r"(?i)\bbearer\s+\S+"), "Bearer ***"),
    (
        re.compile(
            r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|cookie)[A-Za-z0-9_]*(\s*[=:]\s*|\s+)(?!\*\*\*)\S+"
        ),
        r"\1\2***",
    ),
    (re.compile(r"[A-Za-z0-9+/=_-]{48,}"), "***"),  # long opaque strings (keys, tokens, base64); git shas stay
]


def redact(line: str) -> str:
    for rx, rep in _RULES:
        line = rx.sub(rep, line)
    return line[:LINE_CHARS]


def tail(text: str, n: int = TAIL_LINES) -> list[str]:
    return [redact(x) for x in text.splitlines()[-n:]]


class OpsSource(Protocol):
    def collect(self) -> dict[str, Any]: ...


class S3OpsSource:
    """Reads the runners' files with the App VM's instance role (read-only on status/ and history/recluster/)."""

    def __init__(self, ops_bucket: str, data_bucket: str | None, region: str, client: Any = None) -> None:
        self.ops, self.data, self.region, self._client = ops_bucket, data_bucket, region, client

    def client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            cfg = Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 2})
            self._client = boto3.client("s3", region_name=self.region, config=cfg)
        return self._client

    def _keys(self, bucket: str, prefix: str, pages: int = MAX_LIST_PAGES) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i, page in enumerate(self.client().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)):
            out += page.get("Contents", [])
            if i + 1 >= pages:
                break
        return out

    def _read(self, bucket: str, key: str, last_bytes: int | None = None) -> str:
        kw = {"Range": f"bytes=-{last_bytes}"} if last_bytes else {}
        return self.client().get_object(Bucket=bucket, Key=key, **kw)["Body"].read().decode("utf-8", "replace")

    def ops_steps(self) -> list[dict[str, Any]]:
        objs = sorted(self._keys(self.ops, "status/ops/"), key=lambda o: o["LastModified"], reverse=True)
        steps = []
        for o in objs[:MAX_STEPS]:
            if not o["Key"].endswith(".json"):
                continue
            try:
                d = json.loads(self._read(self.ops, o["Key"]))
            except ValueError:
                continue
            steps.append(
                {
                    "step": str(d.get("step", ""))[:120],
                    "state": str(d.get("state", "unknown"))[:20],
                    "command": redact(str(d.get("command", ""))),
                    "commit": str(d.get("commit", ""))[:12],
                    "rc": d.get("rc") if isinstance(d.get("rc"), int) else None,
                    "started": d.get("started"),
                    "updated": d.get("updated"),
                    "tail": [redact(str(x)) for x in d.get("tail", [])][-TAIL_LINES:],
                }
            )
        return sorted(steps, key=lambda s: s["step"])

    def recluster(self) -> dict[str, Any]:
        if not self.data:
            return {"steps": [], "markers": []}
        steps = []
        for o in sorted(self._keys(self.data, "history/recluster/logs/"), key=lambda o: o["Key"]):
            if not o["Key"].endswith(".log"):
                continue
            text = self._read(self.data, o["Key"], TAIL_BYTES)
            steps.append(
                {
                    "step": o["Key"].rsplit("/", 1)[-1].removesuffix(".log"),
                    "updated": o["LastModified"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "tail": tail(text),
                }
            )
        markers = [
            {
                "path": o["Key"].removeprefix("history/recluster/"),
                "state": "done" if o["Key"].endswith("/DONE") else "failed",
                "updated": o["LastModified"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for o in self._keys(self.data, "history/recluster/")
            if o["Key"].endswith(("/DONE", "/FAILED"))
        ]
        return {"steps": steps, "markers": sorted(markers, key=lambda m: m["path"])}

    def collect(self) -> dict[str, Any]:
        return {"ops": self.ops_steps(), "recluster": self.recluster()}


def default_source(settings: ApiSettings) -> OpsSource | None:
    if not settings.ops_status_bucket:
        return None
    store = settings.store or ""
    data = store.removeprefix("s3://").split("/")[0] if store.startswith("s3://") else None
    return S3OpsSource(settings.ops_status_bucket, data, settings.ses_region)


def install(
    v1: FastAPI,
    *,
    settings: ApiSettings,
    current_caller: Callable[[Request], Awaitable[Caller | None]],
    source: OpsSource | None = None,
) -> None:
    src = source or default_source(settings)
    want = (settings.ops_token_sha256 or "").strip().lower()
    cache: dict[str, Any] = {"at": 0.0, "body": None}
    lock = asyncio.Lock()

    async def allowed(request: Request) -> bool:
        token = request.headers.get("x-ops-token", "")
        if want and token:
            return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), want)
        caller = await current_caller(request)
        return caller is not None and caller.user.email_verified and caller.user.role == "admin"

    @v1.get("/ops/status", include_in_schema=False)
    async def ops_status(request: Request) -> dict[str, Any]:
        if src is None or not await allowed(request):
            raise ApiError(404, "not_found", "No such endpoint: /api/v1/ops/status")
        async with lock:
            if cache["body"] is None or time.monotonic() - cache["at"] > CACHE_S:
                try:
                    runners = await asyncio.wait_for(asyncio.to_thread(src.collect), 25)
                except Exception as e:  # S3 down or no permission yet: say so, never a stack trace
                    msg = f"Runner status not readable: {type(e).__name__}"
                    raise ApiError(503, "ops_status_unavailable", msg) from None
                cache["body"] = {"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "runners": runners}
                cache["at"] = time.monotonic()
            return cache["body"]
