"""Shared HTTP client, cache and limits for all tools.

Every tool function takes an optional `ctx`. Without one it uses `default_context()`: one per event loop, built
from ToolSettings() (environment). Tests pass their own context with an httpx.MockTransport.
"""

import asyncio
import random
import time
import weakref
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from earthgrep.runlog import get_logger
from earthgrep_tools.cache import Cache
from earthgrep_tools.settings import ToolSettings

log = get_logger("tools")
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class ToolError(RuntimeError):
    """A tool could not answer: the outside service failed after retries, or the input was rejected.
    The message is written for the agent (it is passed on as the tool result)."""

    def __init__(self, service: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{service}: {message}")
        self.service = service
        self.status = status


class ToolContext:
    def __init__(
        self,
        settings: ToolSettings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        cache: Cache | None = None,
    ) -> None:
        self.settings = s = settings or ToolSettings()
        if transport is None and s.ipv4_only:
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
        self.client = httpx.AsyncClient(
            transport=transport,
            headers={"User-Agent": s.user_agent},
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=True,
        )
        self.cache = cache or Cache(s.redis_url, s.cache_prefix, s.cache_ttl_s)
        self._sems: dict[str, asyncio.Semaphore] = {}
        self.sleep: Callable[[float], Awaitable[None]] = asyncio.sleep  # tests replace it to skip backoff waits

    def semaphore(self, service: str, n: int) -> asyncio.Semaphore:
        return self._sems.setdefault(service, asyncio.Semaphore(n))

    async def request(
        self,
        service: str,
        method: str,
        url: str,
        *,
        timeout_s: float,
        min_interval_s: float = 0.0,
        attempts: int | None = None,
        redact: str = "",
        **kw: Any,
    ) -> httpx.Response:
        """Send with retries on 429/5xx/timeouts/connection errors (exponential backoff with jitter, Retry-After
        honoured); a rate-limit slot is taken before every attempt. Raises ToolError on final failure or on any
        other 4xx. `redact` (e.g. a key the URL carries) is replaced by *** in logged and raised error text."""
        n = attempts or self.settings.max_attempts
        err = ""
        status: int | None = None
        for attempt in range(n):
            await self.cache.slot(service, min_interval_s)
            t0 = time.monotonic()
            retry_after = 0.0
            try:
                r = await self.client.request(method, url, timeout=timeout_s, **kw)
            except httpx.RequestError as e:  # timeouts, refused, reset, undecodable bodies
                err, status = f"{type(e).__name__}: {e}"[:300], None
                if redact:
                    err = err.replace(redact, "***")
            else:
                if r.status_code < 400:
                    log.info(
                        "http ok",
                        extra={"service": service, "status": r.status_code, "ms": int(1000 * (time.monotonic() - t0))},
                    )
                    return r
                status, err = r.status_code, f"HTTP {r.status_code}: {r.text[:300]}"
                if redact:
                    err = err.replace(redact, "***")
                if r.status_code not in RETRY_STATUS:
                    raise ToolError(service, err, status)
                retry_after = _retry_after(r)
            log.warning("http retry", extra={"service": service, "attempt": attempt + 1, "error": err[:200]})
            if attempt + 1 < n:
                backoff = self.settings.backoff_s * 2**attempt * (1 + 0.25 * random.random())
                await self.sleep(min(120.0, max(backoff, retry_after)))
        raise ToolError(service, f"failed after {n} attempts: {err}", status)

    async def aclose(self) -> None:
        await self.client.aclose()
        await self.cache.aclose()


def _retry_after(r: httpx.Response) -> float:
    try:
        return float(r.headers.get("Retry-After", 0))
    except ValueError:
        return 0.0


_contexts: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, ToolContext] = weakref.WeakKeyDictionary()


def default_context() -> ToolContext:
    """The context for the running event loop (httpx clients and asyncio locks cannot cross loops)."""
    loop = asyncio.get_running_loop()
    ctx = _contexts.get(loop)
    if ctx is None:
        ctx = _contexts[loop] = ToolContext()
    return ctx


def resolve(ctx: ToolContext | None) -> ToolContext:
    return ctx if ctx is not None else default_context()
