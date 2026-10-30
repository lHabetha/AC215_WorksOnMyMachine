"""Record the fixtures of the offline tests from the live services. Run by hand (needs internet):

    EARTHGREP_TOOLS_IPV4_ONLY=1 uv run python src/tools/tests/record_fixtures.py

Chips are recorded at 64 px to keep the fixtures small.
"""

import asyncio
import base64
import gzip
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from conftest import FIXTURES, request_key

from earthgrep_tools import (
    geocode,
    imagery_chip,
    osm_find,
    wikidata_count,
    wikidata_osm,
    wikidata_search,
    wikidata_sparql,
)
from earthgrep_tools.cache import Cache
from earthgrep_tools.context import ToolContext
from earthgrep_tools.settings import ToolSettings


class Recorder(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport):
        self.inner = inner
        self.records: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        r = await self.inner.handle_async_request(request)
        body = await r.aread()
        if r.status_code < 400:
            self.records.append(
                {
                    "key": request_key(request.method, str(request.url), request.content),
                    "status": r.status_code,
                    "ctype": r.headers.get("content-type", ""),
                    "body": base64.b64encode(body).decode(),
                }
            )
        headers = [(k, v) for k, v in r.headers.items() if k.lower() not in ("content-encoding", "content-length")]
        return httpx.Response(r.status_code, headers=headers, content=body)  # body is already decoded


async def record(name: str, fn) -> None:
    s = ToolSettings(_env_file=None, redis_url=None)
    rec = Recorder(httpx.AsyncHTTPTransport(local_address="0.0.0.0" if s.ipv4_only else None))
    ctx = ToolContext(s, transport=rec, cache=Cache(None))
    try:
        await fn(ctx)
    finally:
        await ctx.aclose()
    FIXTURES.mkdir(exist_ok=True)
    (FIXTURES / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(rec.records).encode(), mtime=0))
    print(name, len(rec.records), "answers")


async def main() -> None:
    which = set(sys.argv[1:])

    async def osm(ctx):
        await osm_find(["leisure=golf_course"], region="US-RI", limit=5, ctx=ctx)

    async def geo(ctx):
        await geocode("Worcester, Massachusetts", ctx=ctx)
        await geocode("Massachusetts", ctx=ctx)
        await geocode("zzzz no such place qqqq", ctx=ctx)

    async def wd(ctx):
        await wikidata_search("Fenway Park", 3, ctx=ctx)
        await wikidata_sparql(
            "SELECT ?item ?itemLabel ?coord WHERE { ?item wdt:P31 wd:Q1048525; wdt:P17 wd:Q30; wdt:P625 ?coord. "
            'SERVICE wikibase:label { bd:serviceParam wikibase:language "en". } } LIMIT 5',
            ctx=ctx,
        )

    async def wd_counts(ctx):  # recorded 29 Oct 2026
        await wikidata_count("Q1048525", "US-MA", ctx=ctx)  # golf courses: bbox + outline
        await wikidata_count("Q1048525", "US", ctx=ctx)  # golf courses: whole country (P17)
        await wikidata_osm(["Q771", "Q49136", "Q2278251"], ctx=ctx)

    async def chips(ctx):
        await imagery_chip(-71.16051, 42.11159, size_m=400, px=64, ctx=ctx)  # inside one item
        await imagery_chip(-71.0625, 42.375, size_m=2000, px=64, ctx=ctx)  # quarter-quad corner: 4 items
        await imagery_chip(-149.9, 61.2, size_m=400, px=64, ctx=ctx)  # Anchorage: no NAIP in the mosaic

    for name, fn in (
        ("osm_ri", osm),
        ("geocode", geo),
        ("wikidata", wd),
        ("wikidata_counts", wd_counts),
        ("naip", chips),
    ):
        if not which or name in which:
            await record(name, fn)


asyncio.run(main())
