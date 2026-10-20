"""wikidata_search and wikidata_sparql, with coordinates (P625) where present.

- wikidata_search: entity search (wbsearchentities on www.wikidata.org), then one SPARQL query for the P625
  coordinates of the hits. Use it to find an item ("Q1048525 golf course") or a class to query by.
- wikidata_sparql: any SELECT query on query.wikidata.org. A LIMIT (wikidata_max_rows) is added when the query
  has none. The first WKT `Point(lon lat)` value of a row becomes its lon/lat; non-Earth globes are skipped.
Wikidata data is CC0. The query service allows 5 parallel queries per client and 60 s of processing per minute;
this module runs at most 2 at a time and sends the shared User-Agent (Wikimedia's policy requires one).
"""

import re
from typing import Any

from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError, resolve
from earthgrep_tools.models import WikidataItem, WikidataResult

ENTITY = "http://www.wikidata.org/entity/"
_POINT = re.compile(r"^\s*Point\(\s*(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\s*\)\s*$")
_LIMIT = re.compile(r"\bLIMIT\s+\d+\s*(OFFSET\s+\d+\s*)?$", re.IGNORECASE)
_QID = re.compile(r"^Q\d+$")


def parse_point(value: str) -> tuple[float, float] | None:
    """(lon, lat) of an Earth WKT point literal; None for other globes (they start with '<...entity/Q...>')."""
    m = _POINT.match(value)
    return (float(m[1]), float(m[2])) if m else None


def _items(data: dict[str, Any]) -> list[WikidataItem]:
    cols = data["head"]["vars"]
    out = []
    for b in data["results"]["bindings"]:
        values = {k: v["value"] for k, v in b.items()}
        qid = label = None
        lonlat = None
        for c in cols:
            v = b.get(c)
            if v is None:
                continue
            val = v["value"]
            if qid is None and v["type"] == "uri" and val.startswith(ENTITY) and _QID.match(val[len(ENTITY) :]):
                qid = val[len(ENTITY) :]
            if lonlat is None and v.get("datatype", "").endswith("wktLiteral"):
                lonlat = parse_point(val)
            if label is None and c.lower().endswith("label"):
                label = val
        desc = next((values[c] for c in cols if c.lower().endswith("description") and c in values), None)
        out.append(
            WikidataItem(
                qid=qid,
                label=label,
                description=desc,
                lon=lonlat[0] if lonlat else None,
                lat=lonlat[1] if lonlat else None,
                values=values,
            )
        )
    return out


async def _sparql(query: str, ctx: ToolContext) -> dict[str, Any]:
    s = ctx.settings
    key = key_hash("sparql", query)
    hit = await ctx.cache.get_json("wikidata", key)
    if hit is not None:
        return hit
    async with ctx.semaphore("wikidata", 2):
        try:
            r = await ctx.request(
                "wikidata",
                "POST",
                s.wikidata_sparql_url,
                data={"query": query},
                headers={"Accept": "application/sparql-results+json"},
                timeout_s=s.wikidata_timeout_s,
                attempts=2,  # a query that hit the 60 s server limit will hit it again
            )
        except ToolError as e:
            if e.status in (None, 500, 502, 504):
                raise ToolError(
                    "wikidata",
                    f"{e}. If the query is slow, drop transitive paths (P131*, P279*) or add a LIMIT",
                    e.status,
                ) from e
            raise
    try:
        d = r.json()
    except ValueError as e:  # the service answers some timeouts with a 200 and a Java stack trace
        raise ToolError("wikidata", f"answer is not JSON (query too slow?): {r.text[:200]}") from e
    await ctx.cache.set_json("wikidata", key, d)
    return d


async def wikidata_sparql(query: str, ctx: ToolContext | None = None) -> WikidataResult:
    """Run a SPARQL SELECT on the Wikidata Query Service. Rows beyond wikidata_max_rows are cut (truncated=True)."""
    ctx = resolve(ctx)
    n = ctx.settings.wikidata_max_rows
    q = query.strip()
    if not q:
        raise ToolError("wikidata", "empty query")
    if not _LIMIT.search(q):
        q = f"{q}\nLIMIT {n + 1}"
    d = await _sparql(q, ctx)
    items = _items(d)
    return WikidataResult(items=items[:n], columns=d["head"]["vars"], truncated=len(items) > n)


async def wikidata_search(text: str, limit: int = 10, ctx: ToolContext | None = None) -> WikidataResult:
    """Wikidata items whose label or alias matches `text` (English), best first, with P625 coordinates."""
    ctx = resolve(ctx)
    s = ctx.settings
    limit = max(1, min(int(limit), 50))
    key = key_hash("wbsearch", text.strip().lower(), limit)
    hits = await ctx.cache.get_json("wikidata", key)
    if hits is None:
        r = await ctx.request(
            "wikidata",
            "GET",
            s.wikidata_api_url,
            params={
                "action": "wbsearchentities",
                "search": text,
                "language": "en",
                "uselang": "en",
                "type": "item",
                "limit": limit,
                "format": "json",
            },
            timeout_s=30,
        )
        hits = r.json().get("search", [])
        await ctx.cache.set_json("wikidata", key, hits)
    if not hits:
        return WikidataResult(items=[], columns=["item", "itemLabel", "coord"])
    values = " ".join(f"wd:{h['id']}" for h in hits)
    d = await _sparql(
        f"SELECT ?item ?coord WHERE {{ VALUES ?item {{ {values} }} OPTIONAL {{ ?item wdt:P625 ?coord }} }}", ctx
    )
    coords: dict[str, tuple[float, float]] = {}
    for it in _items(d):
        if it.qid and it.lon is not None and it.lat is not None and it.qid not in coords:
            coords[it.qid] = (it.lon, it.lat)
    items = [
        WikidataItem(
            qid=h["id"],
            label=h.get("label") or (h.get("display", {}).get("label", {}) or {}).get("value"),
            description=h.get("description"),
            lon=coords.get(h["id"], (None, None))[0],
            lat=coords.get(h["id"], (None, None))[1],
        )
        for h in hits
    ]
    return WikidataResult(items=items, columns=["item", "itemLabel", "coord"])
