import asyncio

import httpx
import pytest

from earthgrep_tools import ToolError
from earthgrep_tools.settings import USER_AGENT


def test_retries_then_succeeds_and_sends_user_agent(mock_ctx):
    seen = []

    def handler(request):
        seen.append(request.headers["user-agent"])
        if len(seen) < 3:
            return httpx.Response(503 if len(seen) == 1 else 429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"ok": True})

    async def go():
        ctx = mock_ctx(handler)
        r = await ctx.request("svc", "GET", "https://example.org/x", timeout_s=5)
        await ctx.aclose()
        return r.json()

    assert asyncio.run(go()) == {"ok": True}
    assert seen == [USER_AGENT] * 3


def test_client_errors_are_not_retried(mock_ctx):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, text="bad query")

    async def go():
        ctx = mock_ctx(handler)
        try:
            await ctx.request("svc", "GET", "https://example.org/x", timeout_s=5)
        finally:
            await ctx.aclose()

    with pytest.raises(ToolError, match="HTTP 400") as e:
        asyncio.run(go())
    assert e.value.status == 400
    assert e.value.service == "svc"
    assert len(calls) == 1


def test_transport_errors_fail_after_max_attempts(mock_ctx):
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ConnectError("refused", request=request)

    async def go():
        ctx = mock_ctx(handler, max_attempts=3)
        try:
            await ctx.request("svc", "GET", "https://example.org/x", timeout_s=5)
        finally:
            await ctx.aclose()

    with pytest.raises(ToolError, match="failed after 3 attempts: ConnectError"):
        asyncio.run(go())
    assert len(calls) == 3
