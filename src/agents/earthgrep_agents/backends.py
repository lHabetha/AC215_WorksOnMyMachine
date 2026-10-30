"""What the harness talks to, behind small interfaces so tests and `make up` can swap in fakes (earthgrep_agents.fakes):

- `LLM`: the Anthropic Messages API (beta surface, for server-side fallbacks), gated by the shared Redis counter
  `claude:inflight` (at most CLAUDE_INFLIGHT_LIMIT calls in flight across every worker);
- `Search`: the search service on eg-core (`/v1/vectors`, `/v1/search`, docs/ms2/agent-contracts.md);
- `Tools`: OSM, geocoding, Wikidata and imagery chips from `earthgrep_tools` (src/tools)."""

import asyncio
import contextlib
import os
import random
import time
from collections.abc import AsyncGenerator
from typing import Any, Protocol

import anthropic
import httpx
from redis.asyncio import Redis

from earthgrep.jobs import INFLIGHT_KEY
from earthgrep.runlog import get_logger

log = get_logger("agents")


class ToolError(Exception):
    """A tool failed in a way the model should read and react to (returned as an is_error tool_result)."""


class ChipUnavailable(Exception):
    """No aerial image at that place (at sea, outside NAIP coverage); `str(e)` says why."""


class LLMUnavailable(Exception):
    """The Anthropic API cannot be used (no key, auth, outage after retries). Ends the job with llm_unavailable."""


class SearchError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LLM(Protocol):
    async def create(self, **params: Any) -> Any: ...


class Search(Protocol):
    async def health(self) -> dict[str, Any]: ...
    async def vectors(self, points: list[dict], polygons: list[dict], max_cells_per_polygon: int) -> dict[str, Any]: ...
    async def search(
        self, vector: list[float], regions: list[str], k_sites: int, exclude: list, merge_m: float | None = None
    ) -> dict[str, Any]: ...


class Tools(Protocol):
    """Results are plain dicts. osm_find -> {places: [{osm_id, name, tags, lon, lat, kind, geometry, area_m2}],
    summary, total, sampled, complete, notes}; wikidata_* -> [{qid, label, lon, lat, ...}]; imagery_chip -> {chip_id,
    png_bytes, ...} or raises ChipUnavailable. `stores_chips`: the tools keep chips for GET /api/v1/chips themselves."""

    stores_chips: bool

    async def osm_find(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> dict: ...
    async def geocode(self, text: str) -> dict | None: ...
    async def wikidata_search(self, text: str, limit: int) -> list[dict]: ...
    async def wikidata_sparql(self, query: str) -> list[dict]: ...
    async def imagery_chip(self, lon: float, lat: float, size_m: int, px: int) -> dict: ...


# ---- Anthropic -------------------------------------------------------------------------------------------------------


class InflightGate:
    """Shared semaphore over all workers: INCR claude:inflight, back off while it is above the limit. The key expires
    after 5 idle minutes, so a crashed worker's unreleased slots heal themselves."""

    def __init__(self, redis: Redis, limit: int) -> None:
        self.redis, self.limit = redis, limit

    async def __aenter__(self) -> None:
        delay = 0.2
        while True:
            n = await self.redis.incr(INFLIGHT_KEY)
            await self.redis.expire(INFLIGHT_KEY, 300)
            if n <= self.limit:
                return
            await self.redis.decr(INFLIGHT_KEY)
            await asyncio.sleep(delay + random.random() * delay)
            delay = min(delay * 2, 3.0)

    async def __aexit__(self, *exc: object) -> None:
        await self.redis.decr(INFLIGHT_KEY)


class AnthropicLLM:
    """`create(**params)` = `client.beta.messages.create`, behind the inflight gate. The SDK retries 429/5xx/connection
    errors (max_retries); what is still failing afterwards becomes LLMUnavailable. If the API rejects the refusal
    fallback parameter, it is dropped for the rest of this process.

    Two keys: ANTHROPIC_API_KEY and, optionally, ANTHROPIC_API_KEY_FALLBACK (another Console workspace with its own
    spending limit). When the active key is rejected, out of credits or still rate limited after the SDK's retries, the
    call is repeated once on the other key, which stays active for KEY_COOLDOWN_S before the first key is tried again.
    Overloaded (529/503) and connection errors are not the key's fault, so they do not switch keys."""

    FALLBACK_BETA = "server-side-fallback-2026-07-01"
    KEY_COOLDOWN_S = 900.0

    def __init__(
        self,
        redis: Redis,
        limit: int,
        api_key: str | None = None,
        fallbacks: bool = True,
        api_key_fallback: str | None = None,
    ) -> None:
        keys = [
            k
            for k in (
                api_key or os.environ.get("ANTHROPIC_API_KEY"),
                api_key_fallback or os.environ.get("ANTHROPIC_API_KEY_FALLBACK"),
            )
            if k
        ]
        self.clients = [anthropic.AsyncAnthropic(api_key=k, max_retries=4, timeout=180.0) for k in keys] or [
            anthropic.AsyncAnthropic(max_retries=4, timeout=180.0)
        ]
        self.gate = InflightGate(redis, limit)
        self.fallbacks = fallbacks
        self.active = 0
        self.switched_at = 0.0

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        if self.active and time.monotonic() - self.switched_at > self.KEY_COOLDOWN_S:
            log.info("trying the first Anthropic key again")
            self.active = 0
        return self.clients[self.active]

    @staticmethod
    def _key_problem(e: anthropic.APIStatusError) -> bool:
        """The key cannot be used now: rejected, out of credits or at its workspace usage limit, or rate limited."""
        if isinstance(e, anthropic.AuthenticationError | anthropic.PermissionDeniedError | anthropic.RateLimitError):
            return True
        msg = str(e).lower()
        return e.status_code == 400 and ("credit balance" in msg or "usage limit" in msg)

    async def _send(self, params: dict[str, Any]) -> Any:
        client = self.client
        try:
            async with self.gate:
                return await client.beta.messages.create(**params)
        except anthropic.APIStatusError as e:
            if len(self.clients) < 2 or not self._key_problem(e):
                raise
            self.active = 1 - self.clients.index(client)
            self.switched_at = time.monotonic()
            log.warning(
                "Anthropic key failed, switching keys",
                extra={"status": e.status_code, "to_key": self.active + 1, "error": str(e)[:300]},
            )
            async with self.gate:
                return await self.clients[self.active].beta.messages.create(**params)

    @contextlib.asynccontextmanager
    async def stream(self, **params: Any) -> AsyncGenerator[Any]:
        """`client.beta.messages.stream(**params)` behind the inflight gate, with the same key failover as create()
        while the stream opens (the request is sent on enter, so a key problem shows there). Errors in the body
        propagate unchanged."""
        params.pop("_fallbacks", None)
        async with self.gate:
            client = self.client
            mgr = client.beta.messages.stream(**params)
            try:
                s = await mgr.__aenter__()
            except anthropic.APIStatusError as e:
                if len(self.clients) < 2 or not self._key_problem(e):
                    raise self._unavailable(e) from e
                self.active = 1 - self.clients.index(client)
                self.switched_at = time.monotonic()
                log.warning("Anthropic key failed on a stream, switching keys", extra={"status": e.status_code})
                mgr = self.clients[self.active].beta.messages.stream(**params)
                try:
                    s = await mgr.__aenter__()
                except anthropic.APIStatusError as e2:
                    raise self._unavailable(e2) from e2
            except anthropic.APIConnectionError as e:
                raise LLMUnavailable(f"Anthropic API unavailable: {type(e).__name__}") from e
            try:
                yield s
            finally:
                await mgr.__aexit__(None, None, None)

    def _unavailable(self, e: anthropic.APIStatusError) -> Exception:
        """LLMUnavailable for what retrying cannot fix now; anything else (a bad request) stays as it is."""
        if isinstance(e, anthropic.AuthenticationError | anthropic.PermissionDeniedError) or self._key_problem(e):
            return LLMUnavailable(f"Anthropic API rejected the key ({e.status_code})")
        if e.status_code in (429, 500, 503, 529):
            return LLMUnavailable(f"Anthropic API unavailable ({e.status_code})")
        return e

    async def create(self, **params: Any) -> Any:
        use_fallback = self.fallbacks and params.pop("_fallbacks", False)
        if use_fallback:
            params = params | {"fallbacks": "default", "betas": [*params.get("betas", []), self.FALLBACK_BETA]}
        try:
            return await self._send(params)
        except anthropic.BadRequestError as e:
            if use_fallback and "fallback" in str(e).lower():
                log.warning("fallbacks rejected, continuing without", extra={"error": str(e)[:300]})
                self.fallbacks = False
                params.pop("fallbacks", None)
                params["betas"] = [b for b in params.get("betas", []) if b != self.FALLBACK_BETA]
                if not params["betas"]:
                    params.pop("betas")
                return await self._send(params)
            if self._key_problem(e):
                raise LLMUnavailable("Anthropic API key has no credits left") from e
            raise
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            raise LLMUnavailable(f"Anthropic API rejected the key ({e.status_code})") from e
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as e:
            raise LLMUnavailable(f"Anthropic API unavailable: {type(e).__name__}") from e
        except anthropic.APIStatusError as e:
            if e.status_code in (529, 503):
                raise LLMUnavailable(f"Anthropic API overloaded ({e.status_code})") from e
            raise


# ---- search service --------------------------------------------------------------------------------------------------


class HttpSearch:
    def __init__(self, base_url: str, token: str | None, layer: str, timeout_s: float = 90.0) -> None:
        self.layer = layer
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers={"X-Internal-Token": token or ""}, timeout=timeout_s
        )

    async def _post(self, path: str, body: dict) -> dict[str, Any]:
        try:
            r = await self.client.post(path, json=body)
        except httpx.HTTPError as e:
            raise SearchError(f"search service unreachable: {type(e).__name__}") from e
        if r.status_code != 200:
            raise SearchError(f"search service answered {r.status_code}: {r.text[:300]}", r.status_code)
        return r.json()

    async def health(self) -> dict[str, Any]:
        try:
            r = await self.client.get("/health", timeout=5.0)
            return r.json()
        except httpx.HTTPError, ValueError:
            return {"status": "down", "loaded": False}

    async def vectors(self, points: list[dict], polygons: list[dict], max_cells_per_polygon: int) -> dict[str, Any]:
        body = {"points": points, "polygons": polygons, "max_cells_per_polygon": max_cells_per_polygon}
        return await self._post("/v1/vectors", body | {"layer": self.layer})

    async def search(
        self, vector: list[float], regions: list[str], k_sites: int, exclude: list, merge_m: float | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "vector": vector,
            "regions": regions,
            "layer": self.layer,
            "k_sites": k_sites,
            "exclude": exclude,
        }
        if merge_m is not None:
            body["merge_m"] = merge_m  # cells closer than this become one site (service default 120 m)
        return await self._post("/v1/search", body)


# ---- earthgrep_tools -------------------------------------------------------------------------------------------------


def _plain(x: Any) -> Any:
    """pydantic models (earthgrep_tools results) -> plain dicts/lists; leaves bytes alone."""
    if hasattr(x, "model_dump"):
        return x.model_dump()
    if isinstance(x, list | tuple):
        return [_plain(v) for v in x]
    return x


class EarthgrepTools:
    """Adapter over the `earthgrep_tools` package (src/tools, docs/ms2/tools.md): pydantic results -> dicts, its
    ToolError (message written for the model) -> ToolError. Chips are cached by the package in Redis for 24 h and
    served from there (earthgrep_tools.get_chip_png), so the harness does not store a second copy."""

    stores_chips = True

    def __init__(self) -> None:
        import earthgrep_tools as t

        self.t = t

    async def _call(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except self.t.ToolError as e:
            raise ToolError(str(e)) from e

    async def osm_find(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> dict:
        res = await self._call(self.t.osm_find, tags, region=region, bbox=bbox, limit=limit)
        keep = ("places", "total", "sampled", "complete", "notes")
        return {k: v for k, v in res.model_dump().items() if k in keep} | {"summary": res.summary()}

    async def geocode(self, text: str) -> dict | None:
        return _plain(await self._call(self.t.geocode, text))

    async def wikidata_search(self, text: str, limit: int) -> list[dict]:
        return _plain((await self._call(self.t.wikidata_search, text, limit=limit)).items)

    async def wikidata_sparql(self, query: str) -> list[dict]:
        return _plain((await self._call(self.t.wikidata_sparql, query)).items)

    async def imagery_chip(self, lon: float, lat: float, size_m: int, px: int) -> dict:
        chip = await self._call(self.t.imagery_chip, lon, lat, size_m=size_m, px=px)
        if not chip.ok or not chip.png_bytes:
            raise ChipUnavailable(chip.reason or "no aerial image here")
        return chip.model_dump()
