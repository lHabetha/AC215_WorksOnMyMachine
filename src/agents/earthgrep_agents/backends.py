"""What the harness talks to, behind small interfaces so tests and `make up` can swap in fakes (earthgrep_agents.fakes):

- `LLM`: the Anthropic Messages API (beta surface, for server-side fallbacks), gated by the shared Redis counter
  `claude:inflight` (at most CLAUDE_INFLIGHT_LIMIT calls in flight across every worker);
- `Search`: the search service on eg-core (`/v1/vectors`, `/v1/search`, docs/ms2/agent-contracts.md);
- `Tools`: OSM, geocoding, Wikidata and imagery chips from `earthgrep_tools` (src/tools)."""

import asyncio
import random
from typing import Any, Protocol

import anthropic
import httpx
from redis.asyncio import Redis

from earthgrep.jobs import INFLIGHT_KEY
from earthgrep.runlog import get_logger

log = get_logger("agents")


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
    async def search(self, vector: list[float], regions: list[str], k_sites: int, exclude: list) -> dict[str, Any]: ...


class Tools(Protocol):
    async def osm_find(
        self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int
    ) -> list[dict]: ...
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
    fallback parameter, it is dropped for the rest of this process."""

    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, redis: Redis, limit: int, api_key: str | None = None, fallbacks: bool = True) -> None:
        self.client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=4, timeout=180.0)
        self.gate = InflightGate(redis, limit)
        self.fallbacks = fallbacks

    async def create(self, **params: Any) -> Any:
        use_fallback = self.fallbacks and params.pop("_fallbacks", False)
        if use_fallback:
            params = params | {"fallbacks": "default", "betas": [*params.get("betas", []), self.FALLBACK_BETA]}
        try:
            async with self.gate:
                return await self.client.beta.messages.create(**params)
        except anthropic.BadRequestError as e:
            if use_fallback and "fallback" in str(e).lower():
                log.warning("fallbacks rejected, continuing without", extra={"error": str(e)[:300]})
                self.fallbacks = False
                params.pop("fallbacks", None)
                params["betas"] = [b for b in params.get("betas", []) if b != self.FALLBACK_BETA]
                if not params["betas"]:
                    params.pop("betas")
                async with self.gate:
                    return await self.client.beta.messages.create(**params)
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

    async def search(self, vector: list[float], regions: list[str], k_sites: int, exclude: list) -> dict[str, Any]:
        body = {"vector": vector, "regions": regions, "layer": self.layer, "k_sites": k_sites, "exclude": exclude}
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
    """Adapter over the `earthgrep_tools` package (src/tools, docs/ms2/tools.md). Imported lazily, so the worker starts
    (and fails one job with a clear message) even if the package is missing."""

    def __init__(self, redis: Redis) -> None:
        import earthgrep_tools as t  # ty: ignore[unresolved-import]

        self.t = t
        self.redis = redis

    async def osm_find(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> list[dict]:
        return _plain(await self.t.osm_find(tags, region=region, bbox=bbox, limit=limit))

    async def geocode(self, text: str) -> dict | None:
        return _plain(await self.t.geocode(text))

    async def wikidata_search(self, text: str, limit: int) -> list[dict]:
        return _plain(await self.t.wikidata_search(text, limit=limit))

    async def wikidata_sparql(self, query: str) -> list[dict]:
        return _plain(await self.t.wikidata_sparql(query))

    async def imagery_chip(self, lon: float, lat: float, size_m: int, px: int) -> dict:
        return _plain(await self.t.imagery_chip(lon, lat, size_m=size_m, px=px))
