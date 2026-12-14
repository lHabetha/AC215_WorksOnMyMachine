"""osm_find on PostGIS: the Geo VM's US OpenStreetMap database (infra/geo/, docs/ms2/geo.md).

Selected with EARTHGREP_OSM_BACKEND=postgis and EARTHGREP_OSM_DSN (role osm_reader); osm.osm_find dispatches here and
falls back to Overpass on PostgisUnavailable. Same inputs and OsmFindResult as the Overpass backend:

- Tables (infra/geo/earthgrep-osm.lua): osm_polygons (closed ways that are areas, multipolygon/boundary relations;
  area_m2), osm_lines (other tagged ways), osm_points (tagged nodes); all tags as jsonb; regions (the index's 581
  regions, infra/aws/osm/regions.sql; a whole country = any of its regions).
- Tag filters (osm.parse_conditions) become SQL: k=v -> tags @> '{"k": "v"}' (GIN jsonb_path_ops); k -> tags ? 'k';
  k=a|b -> either containment; k~re -> tags ? 'k' AND tags->>'k' ~ re; k!=v and k!~re also match objects without
  the key, as in Overpass. Filters are ORed, the conditions of one filter ANDed. Bare keys and regexes use the
  partial key indexes of infra/geo/indexes.sql (leisure, landuse, amenity, power, man_made, natural, building).
- Areas as in Overpass (osm.resolve_area): a place belongs to a state when its centre (a node itself, else the centre
  of its bbox, like Overpass `out center`) lies in the state outline; bbox = the outline touches the bbox; CONUS = the
  centre lies in one of the 49 searchable regions. All of CONUS is scanned in one query, so `complete` stays True.
- Step 1 fetches ids + centres of up to osm_pg_max_candidates matches, in a seeded hash order, with the exact total.
  Step 2 samples them with osm._sample (ways/relations first, seeded) and fetches tags and outlines of the sample only;
  outlines are simplified with osm.simplify_to (<= 200 vertices). When step 1 runs past osm_pg_timeout_s (millions of
  matches), it is repeated without counting: the sample then comes from the first matches found, `total` is a lower
  bound and `complete` is False. The counted query sorts every match (seeded order + count), the uncounted one stops
  at the cap, so with osm_pg_count_timeout_s > 0 (off by default) the counting attempt gets only that long before
  the uncounted query runs.
- Rare tags go tag-first: the planner cannot estimate jsonb containment (it assumes 0.1 % of rows) and ANDs the tags
  GIN with the geometry GiST, whose scan over a large region (14.5 M entries for DE-BY) costs 15-50 s when cold
  (28 Oct 2026, 43-country database). So a probe first counts the matches of the tag filter alone, up to
  osm_pg_tag_first_max per table; when no table exceeds it, step 1 tests the area without the geometry index
  (ST_Envelope(geom) && env, and a point's centre as ST_Envelope(geom)), reading only the tagged rows: all 28,483
  golf polygons, 783 of them in US-TX, in 0.25 s with 663 cold blocks. Filters with a purely negative condition
  (!=, !~ only) have no index to probe and always take the geometry path.
"""

import json
import time
from typing import Any

from earthgrep_tools import states as rg
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import OsmFindResult, Place
from earthgrep_tools.osm import MAX_LIMIT, Cond, _sample, check_tags, parse_conditions, resolve_area, simplify_to

OSM_TYPES = {"N": "node", "W": "way", "R": "relation"}
# Keys with a partial expression index (infra/geo/indexes.sql): only these answer `tags ? k` from an index
KEY_INDEXES = {"leisure", "landuse", "amenity", "power", "man_made", "natural", "building"}
# (table, kind of its places)
TABLES = (("osm_polygons", "polygon"), ("osm_lines", "line"), ("osm_points", "point"))


class PostgisUnavailable(Exception):
    """The database cannot be used at all (no DSN, unreachable, not imported): osm_find falls back to Overpass."""


def conditions_sql(conds: list[Cond]) -> Any:
    """AND of one filter's conditions on the jsonb column `tags` (psycopg sql.Composed; values are SQL literals)."""
    from psycopg import sql

    parts = []
    for k, op, v in conds:
        key = sql.Literal(k)
        if op is None or v is None:
            parts.append(sql.SQL("tags ? {}").format(key))
        elif op == "=":
            alts = [
                sql.SQL("tags @> {}::jsonb").format(sql.Literal(json.dumps({k: one}, ensure_ascii=False)))
                for one in v.split("|")
            ]
            parts.append(alts[0] if len(alts) == 1 else sql.SQL("({})").format(sql.SQL(" OR ").join(alts)))
        elif op == "!=":
            parts.append(sql.SQL("NOT tags @> {}::jsonb").format(sql.Literal(json.dumps({k: v}, ensure_ascii=False))))
        elif op == "~":
            # `tags ? k AND` changes nothing (no key: no match) but lets the partial key indexes (indexes.sql) help
            parts.append(sql.SQL("tags ? {} AND (tags ->> {}) ~ {}").format(key, key, sql.Literal(v)))
        elif op == "!~":
            parts.append(sql.SQL("NOT coalesce((tags ->> {}) ~ {}, false)").format(key, sql.Literal(v)))
        else:  # parse_conditions only produces the operators above
            raise ToolError("osm_find", f"unsupported operator {op!r}")
    return sql.SQL(" AND ").join(parts)


def _centre_sql(table: str, tag_first: bool = False) -> Any:
    from psycopg import sql

    if table == "osm_points":
        # ST_Envelope of a point is the point; as an expression it keeps ST_Intersects(r.geom, ...) off the GiST
        return sql.SQL("ST_Envelope(geom)" if tag_first else "geom")
    return sql.SQL("ST_Point((ST_XMin(geom) + ST_XMax(geom)) / 2, (ST_YMin(geom) + ST_YMax(geom)) / 2, 4326)")


def _area_sql(
    table: str, area: str, keep: set[str] | None, box: tuple[float, float, float, float], tag_first: bool = False
) -> Any:
    from psycopg import sql

    env = sql.SQL("ST_MakeEnvelope({}, {}, {}, {}, 4326)").format(*(sql.Literal(float(x)) for x in box))
    c = _centre_sql(table, tag_first)
    # tag_first: the same test on an expression, which the geometry GiST cannot serve (see the module docstring)
    g = sql.SQL("ST_Envelope(geom)" if tag_first else "geom")
    if keep is None:  # plain bbox: the outline touches it
        if tag_first:
            return sql.SQL("ST_Envelope(geom) && {env} AND ST_Intersects(ST_SetSRID(geom, 4326), {env})").format(
                env=env
            )
        return sql.SQL("ST_Intersects(geom, {})").format(env)
    if area == "CONUS":
        return sql.SQL(
            "{g} && {env} AND EXISTS (SELECT 1 FROM regions r WHERE r.searchable AND r.geom && {c} "
            "AND ST_Intersects(r.geom, {c}))"
        ).format(g=g, env=env, c=c)
    if len(keep) == 1:
        (rid,) = keep
        return sql.SQL("{g} && {env} AND ST_Intersects((SELECT r.geom FROM regions r WHERE r.id = {rid}), {c})").format(
            g=g, env=env, rid=sql.Literal(rid), c=c
        )
    # a whole country: the centre lies in one of its regions
    return sql.SQL(
        "{g} && {env} AND EXISTS (SELECT 1 FROM regions r WHERE r.id = ANY({ids}) AND r.geom && {c} "
        "AND ST_Intersects(r.geom, {c}))"
    ).format(g=g, env=env, ids=sql.Literal(sorted(keep)), c=c)


def tag_sql(conds: list[list[Cond]]) -> Any:
    """OR of the filters (each an AND of conditions)."""
    from psycopg import sql

    return sql.SQL(" OR ").join(sql.SQL("({})").format(conditions_sql(c)) for c in conds)


def probe_ok(conds: list[list[Cond]]) -> bool:
    """Every filter has a condition an index can answer (k=v: the GIN; bare key or regex: a partial key index), so the
    tag-only probe never scans a table."""
    return all(any(op == "=" or (op in (None, "~") and k in KEY_INDEXES) for k, op, _ in c) for c in conds)


def probe_sql(table: str, conds: list[list[Cond]], cap: int) -> Any:
    """How many objects of one table match the tag filter alone, counted up to cap + 1."""
    from psycopg import sql

    return sql.SQL("SELECT count(*) FROM (SELECT 1 FROM {t} WHERE {tags} LIMIT {n}) s").format(
        t=sql.Identifier(table), tags=tag_sql(conds), n=sql.Literal(cap + 1)
    )


def candidates_sql(
    conds: list[list[Cond]],
    area: str,
    keep: set[str] | None,
    box: tuple[float, float, float, float],
    seed: str,
    cap: int,
    count: bool,
    tag_first: bool = False,
) -> Any:
    """Step 1: kind, osm_type, osm_id, centre (cx, cy) and (count=True) the total of all matches, in seeded order."""
    from psycopg import sql

    tags = tag_sql(conds)
    selects = []
    for table, kind in TABLES:
        c = _centre_sql(table)
        selects.append(
            sql.SQL(
                "SELECT {kind} AS kind, osm_type, osm_id, ST_X({c}) AS cx, ST_Y({c}) AS cy FROM {t} "
                "WHERE ({tags}) AND {area}"
            ).format(
                kind=sql.Literal(kind),
                c=c,
                t=sql.Identifier(table),
                tags=tags,
                area=_area_sql(table, area, keep, box, tag_first),
            )
        )
    union = sql.SQL(" UNION ALL ").join(selects)
    if count:
        return sql.SQL(
            "SELECT kind, osm_type, osm_id, cx, cy, count(*) OVER () AS total FROM ({u}) m "
            "ORDER BY md5({seed} || osm_type || osm_id::text) LIMIT {cap}"
        ).format(u=union, seed=sql.Literal(seed), cap=sql.Literal(cap))
    return sql.SQL("SELECT kind, osm_type, osm_id, cx, cy, NULL::bigint AS total FROM ({u}) m LIMIT {cap}").format(
        u=union, cap=sql.Literal(cap + 1)
    )


def details_sql(table: str, ids: list[tuple[str, int]]) -> Any:
    """Step 2: tags (+ outline WKB and area for polygons) of the sampled places of one table."""
    from psycopg import sql

    values = sql.SQL(", ").join(sql.SQL("({}, {})").format(sql.Literal(t), sql.Literal(i)) for t, i in ids)
    cols = "ST_AsBinary(geom) AS wkb, area_m2" if table == "osm_polygons" else "NULL::bytea AS wkb, NULL AS area_m2"
    return sql.SQL(
        "SELECT osm_type, osm_id, tags, " + cols + " FROM {t} WHERE (osm_type, osm_id) IN (VALUES {v})"
    ).format(t=sql.Identifier(table), v=values)


def statement_timeout_sql(seconds: float) -> Any:
    """SET statement_timeout for the following statements of the connection (whole milliseconds, at least 1)."""
    from psycopg import sql

    return sql.SQL("SET statement_timeout = {}").format(sql.Literal(max(1, int(1000 * seconds))))


def _endpoint(dsn: str) -> str:
    from psycopg.conninfo import conninfo_to_dict

    d = conninfo_to_dict(dsn)
    return f"postgis://{d.get('host', 'localhost')}:{d.get('port', 5432)}/{d.get('dbname', '')}"


async def osm_find_postgis(
    tags: list[str],
    region: str | None = None,
    bbox: list[float] | None = None,
    limit: int = 50,
    ctx: ToolContext | None = None,
) -> OsmFindResult:
    """osm_find on PostGIS (see the module docstring). Raises PostgisUnavailable when the database cannot be used."""
    import psycopg
    import shapely
    from shapely.geometry import mapping

    from earthgrep_tools.context import resolve

    ctx = resolve(ctx)
    s = ctx.settings
    t0 = time.monotonic()
    filters = check_tags(tags)
    conds = [parse_conditions(t) for t in tags]
    limit = max(1, min(int(limit), MAX_LIMIT))
    notes: list[str] = []
    area, keep, box = resolve_area(region, bbox, notes)
    seed = key_hash(filters, area, box)
    if s.osm_dsn is None or not s.osm_dsn.get_secret_value():
        raise PostgisUnavailable("EARTHGREP_OSM_DSN is not set")
    dsn = s.osm_dsn.get_secret_value()
    try:
        conn = await psycopg.AsyncConnection.connect(
            dsn,
            connect_timeout=s.osm_pg_connect_timeout_s,
            autocommit=True,
            options=f"-c statement_timeout={int(1000 * s.osm_pg_timeout_s)}",
        )
    except psycopg.Error as e:
        raise PostgisUnavailable(f"cannot connect: {str(e).strip()[:200]}") from e

    complete = True
    try:
        async with conn:
            cap = s.osm_pg_max_candidates
            tag_first = False
            if s.osm_pg_tag_first_max and probe_ok(conds):
                # Without seq scans the probe walks the tag indexes only (the planner may otherwise scan the table,
                # trusting its 0.1 % guess to fill the LIMIT early).
                await conn.execute("SET enable_seqscan = off")
                n = 0
                for table, _ in TABLES:
                    cur = await conn.execute(probe_sql(table, conds, s.osm_pg_tag_first_max))
                    n = int((await cur.fetchone() or (0,))[0])
                    if n > s.osm_pg_tag_first_max:
                        break
                tag_first = n <= s.osm_pg_tag_first_max
                if not tag_first:
                    await conn.execute("RESET enable_seqscan")
            # osm_pg_count_timeout_s: a shorter statement timeout for the counted query only (off: 0)
            count_s = s.osm_pg_count_timeout_s if 0 < s.osm_pg_count_timeout_s < s.osm_pg_timeout_s else 0.0
            if count_s:
                await conn.execute(statement_timeout_sql(count_s))
            try:
                cur = await conn.execute(
                    candidates_sql(conds, area, keep, box, seed, cap, count=True, tag_first=tag_first)
                )
                rows = await cur.fetchall()
                total = int(rows[0][5]) if rows else 0
                if total > cap:
                    notes.append(f"{total} matches: sample drawn from {cap} of them (seeded)")
            except psycopg.errors.QueryCanceled:
                if count_s:  # the uncounted query gets the full time again
                    await conn.execute(statement_timeout_sql(s.osm_pg_timeout_s))
                cur = await conn.execute(
                    candidates_sql(conds, area, keep, box, seed, cap, count=False, tag_first=tag_first)
                )
                rows = await cur.fetchall()
                total = len(rows)
                complete = False
                notes.append(
                    f"too many matches to count in {count_s or s.osm_pg_timeout_s:g} s: total is a lower bound and the "
                    "sample comes from the first matches found; narrow the region or the tags"
                )
            else:
                if count_s:
                    await conn.execute(statement_timeout_sql(s.osm_pg_timeout_s))
            if tag_first:
                await conn.execute("RESET enable_seqscan")
            cands = [
                {"type": OSM_TYPES[t], "id": int(i), "_t": t, "_kind": kind, "_c": (float(x), float(y))}
                for kind, t, i, x, y, _ in rows
            ]
            cands.sort(key=lambda c: (c["_t"], c["id"]))  # order-independent seeded sample
            chosen = _sample(cands, limit, seed)
            details: dict[tuple[str, int], tuple[dict[str, Any], Any, float | None]] = {}
            for table, kind in TABLES:
                ids = [(c["_t"], c["id"]) for c in chosen if c["_kind"] == kind]
                if not ids:
                    continue
                cur = await conn.execute(details_sql(table, ids))
                for t, i, tg, wkb, a in await cur.fetchall():
                    details[(t, int(i))] = (tg, shapely.from_wkb(bytes(wkb)) if wkb is not None else None, a)
    except psycopg.errors.UndefinedTable as e:
        raise PostgisUnavailable(f"database has no OSM tables ({str(e).strip()[:120]})") from e
    except psycopg.errors.QueryCanceled as e:
        raise ToolError("osm_find", f"PostGIS query timed out after {s.osm_pg_timeout_s:.0f} s; narrow the area") from e
    except psycopg.OperationalError as e:
        raise PostgisUnavailable(f"connection lost: {str(e).strip()[:200]}") from e
    except psycopg.Error as e:
        raise ToolError("osm_find", f"PostGIS query failed: {str(e).strip()[:300]}") from e

    places = []
    for c in chosen:
        tg, poly, a = details.get((c["_t"], c["id"]), ({}, None, None))
        tags_ = {str(k): str(v) for k, v in (tg or {}).items()}
        places.append(
            Place(
                osm_id=f"{c['type']}/{c['id']}",
                osm_type=c["type"],
                name=tags_.get("name"),
                tags=tags_,
                lon=round(c["_c"][0], 7),
                lat=round(c["_c"][1], 7),
                kind=c["_kind"],
                geometry=mapping(simplify_to(poly)) if poly is not None else None,
                area_m2=round(float(a), 1) if a is not None else None,
                region=rg.region_of(*c["_c"]),
            )
        )
    places.sort(key=lambda p: (p.kind != "polygon", -(p.area_m2 or 0)))
    return OsmFindResult(
        places=places,
        total=total,
        sampled=total > limit,
        complete=complete,
        filters=filters,
        area=area,
        endpoint=_endpoint(dsn),
        notes=notes,
        ms=int(1000 * (time.monotonic() - t0)),
        backend="postgis",
    )
