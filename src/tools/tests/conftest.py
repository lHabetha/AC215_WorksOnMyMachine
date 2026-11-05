"""Offline tests replay HTTP answers recorded from the real services (record_fixtures.py, 20 Oct 2026)."""

import base64
import gzip
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
import pytest

from earthgrep_tools.cache import Cache
from earthgrep_tools.context import ToolContext
from earthgrep_tools.settings import ToolSettings

FIXTURES = Path(__file__).parent / "fixtures"


def request_key(method: str, url: str, body: bytes) -> str:
    """Method + URL with sorted query + body; the same for the recorder and the replayer."""
    u = urlsplit(url)
    q = urlencode(sorted(parse_qsl(u.query)))
    return f"{method} {u.scheme}://{u.netloc}{u.path}?{q} {body.decode(errors='replace')}"


class Replay(httpx.AsyncBaseTransport):
    def __init__(self, names: list[str]):
        self.answers: dict[str, list[dict]] = {}
        for n in names:
            for rec in json.loads(gzip.decompress((FIXTURES / f"{n}.json.gz").read_bytes())):
                self.answers.setdefault(rec["key"], []).append(rec)
        self.calls: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        key = request_key(request.method, str(request.url), request.content)
        self.calls.append(key)
        if key not in self.answers:
            raise AssertionError(f"no recorded answer for {key[:300]}")
        rec = self.answers[key][0]
        return httpx.Response(
            rec["status"], headers={"content-type": rec["ctype"]}, content=base64.b64decode(rec["body"])
        )


def offline_settings(**kw: Any) -> ToolSettings:
    # imagery_sources: NAIP only, so the NAIP tests never fall through to Sentinel-2 (test_sources.py tests the router)
    merged: dict[str, Any] = {
        "overpass_min_interval_s": 0,
        "backoff_s": 0,
        "redis_url": None,
        "imagery_sources": "naip",
    } | kw
    return ToolSettings(_env_file=None, **merged)


class ReplayContext(ToolContext):
    transport: Replay


@pytest.fixture
def replay_ctx():
    """replay_ctx("osm_ri") -> ToolContext answering from fixtures/osm_ri.json.gz; no sleeps."""
    made = []

    def make(*names: str, **kw) -> ReplayContext:
        s = offline_settings(**kw)
        t = Replay(list(names))
        ctx = ReplayContext(s, transport=t, cache=Cache(None, s.cache_prefix, s.cache_ttl_s))
        ctx.transport = t
        made.append(ctx)
        return ctx

    return make


def make_mock_ctx(handler, **kw) -> ToolContext:
    s = offline_settings(**kw)
    ctx = ToolContext(s, transport=httpx.MockTransport(handler), cache=Cache(None, s.cache_prefix, s.cache_ttl_s))

    async def no_sleep(delay: float) -> None:
        return None

    ctx.sleep = no_sleep
    return ctx


@pytest.fixture
def mock_ctx():
    """mock_ctx(handler, **settings) -> ToolContext on an httpx.MockTransport; backoff sleeps are skipped."""
    return make_mock_ctx


@pytest.fixture(autouse=True)
def _wayback_breaker_closed():
    """esri.BREAKER is per process: every test starts with it closed."""
    from earthgrep_tools import esri

    esri.BREAKER.reset()
    yield
    esri.BREAKER.reset()
