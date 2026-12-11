"""PostGIS backend of osm_find (osm_pg.py).

Without a database: SQL translation, settings, and the fallback to Overpass. With one (marker `postgis`): a local
PostGIS holding the Rhode Island extract, built like the Geo VM by src/tools/tests/postgis_ri.sh, and
EARTHGREP_TEST_OSM_DSN=postgresql://osm_reader:dev-only-reader@127.0.0.1:5433/osm. The equivalence test compares it
with the Overpass answer recorded on 20 Oct 2026 (fixtures/osm_ri.json.gz).
"""

import asyncio
import os

import psycopg
import pytest
import shapely
from shapely.geometry import shape

from earthgrep_tools import ToolError, osm_find
from earthgrep_tools.osm import parse_conditions
from earthgrep_tools.osm_pg import PostgisUnavailable, candidates_sql, conditions_sql, osm_find_postgis, probe_ok
from earthgrep_tools.settings import ToolSettings

DSN = os.environ.get("EARTHGREP_TEST_OSM_DSN")
needs_db = pytest.mark.skipif(not DSN, reason="set EARTHGREP_TEST_OSM_DSN (src/tools/tests/postgis_ri.sh)")


def sql_text(filter_text: str) -> str:
    return conditions_sql(parse_conditions(filter_text)).as_string(None)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("leisure=golf_course", 'tags @> \'{"leisure": "golf_course"}\'::jsonb'),
        ("leisure", "tags ? 'leisure'"),
        ("leisure=*", "tags ? 'leisure'"),
        (
            "sport=golf|tennis",
            '(tags @> \'{"sport": "golf"}\'::jsonb OR tags @> \'{"sport": "tennis"}\'::jsonb)',
        ),
        ("name~Airport", "tags ? 'name' AND (tags ->> 'name') ~ 'Airport'"),
        ("access!=private", 'NOT tags @> \'{"access": "private"}\'::jsonb'),
        ("name!~^Old", "NOT coalesce((tags ->> 'name') ~ '^Old', false)"),
        (
            "power=plant,plant:source=solar",
            'tags @> \'{"power": "plant"}\'::jsonb AND tags @> \'{"plant:source": "solar"}\'::jsonb',
        ),
    ],
)
def test_conditions_sql(text, want):
    assert sql_text(text) == want


def test_conditions_sql_quotes_values():
    # values are SQL literals: a quote cannot end the string
    assert sql_text("name=Joe's") == "tags @> '{\"name\": \"Joe''s\"}'::jsonb"
    assert sql_text("name~a'b") == "tags ? 'name' AND (tags ->> 'name') ~ 'a''b'"


@pytest.mark.parametrize(
    ("tags", "want"),
    [
        (["leisure=golf_course"], True),
        (["leisure"], True),  # partial key index
        (["shop"], False),  # no index answers `tags ? 'shop'`
        (["name~Airport"], False),
        (["aeroway=aerodrome,name~Airport"], True),
        (["building!=yes"], False),
        (["leisure=golf_course", "access!=private"], False),  # every filter must be probe-able
    ],
)
def test_probe_ok(tags, want):
    assert probe_ok([parse_conditions(t) for t in tags]) is want


@pytest.mark.parametrize("keep", [None, {"DE-BY"}, {"DE-BY", "DE-BW"}])
def test_tag_first_keeps_the_geometry_index_out(keep):
    conds = [parse_conditions("leisure=golf_course")]
    args = (conds, "DE-BY", keep, (8.9, 47.2, 13.9, 50.6), "seed", 100, True)
    geo = candidates_sql(*args).as_string(None)
    tag = candidates_sql(*args, tag_first=True).as_string(None)
    assert "geom && ST_MakeEnvelope" in geo or "ST_Intersects(geom, ST_MakeEnvelope" in geo
    assert "geom && ST_MakeEnvelope" not in tag
    assert "ST_Intersects(geom, ST_MakeEnvelope" not in tag
    assert "ST_Envelope(geom) && ST_MakeEnvelope" in tag
    if keep:  # a point's centre is the indexed column itself: tag-first wraps it too
        assert ", geom))" not in tag
        assert ", geom))" in geo


def test_settings_backend_from_environment(monkeypatch):
    assert ToolSettings(_env_file=None).osm_backend == "overpass"
    monkeypatch.setenv("EARTHGREP_OSM_BACKEND", "postgis")
    monkeypatch.setenv("EARTHGREP_OSM_DSN", "postgresql://osm_reader:secret@eg-geo:5432/osm")
    s = ToolSettings(_env_file=None)
    assert s.osm_backend == "postgis"
    assert s.osm_dsn is not None
    assert "secret" not in repr(s)
    monkeypatch.setenv("EARTHGREP_OSM_BACKEND", "sqlite")
    with pytest.raises(ValueError, match=r"osm_backend|EARTHGREP_OSM_BACKEND"):
        ToolSettings(_env_file=None)


@pytest.mark.parametrize(
    "dsn",
    [None, "postgresql://osm_reader:x@127.0.0.1:1/osm"],  # no DSN; nothing listening on port 1
)
def test_postgis_unavailable_falls_back_to_overpass(replay_ctx, dsn):
    async def go():
        ctx = replay_ctx("osm_ri", osm_backend="postgis", osm_dsn=dsn, osm_pg_connect_timeout_s=2)
        res = await osm_find(["leisure=golf_course"], region="US-RI", limit=5, ctx=ctx)
        await ctx.aclose()
        return res

    res = asyncio.run(go())
    assert res.backend == "overpass"
    assert res.fallback
    assert "PostGIS unavailable" in res.notes[0]
    assert "[PostGIS unavailable, answered by Overpass]" in res.summary()
    assert len(res.places) == 5


def test_postgis_backend_reports_unavailable_without_dsn():
    from earthgrep_tools.cache import Cache
    from earthgrep_tools.context import ToolContext

    async def go():
        ctx = ToolContext(ToolSettings(_env_file=None, redis_url=None, osm_backend="postgis"), cache=Cache(None))
        try:
            await osm_find_postgis(["leisure=golf_course"], region="US-RI", ctx=ctx)
        finally:
            await ctx.aclose()

    with pytest.raises(PostgisUnavailable, match="EARTHGREP_OSM_DSN"):
        asyncio.run(go())


class SlowCountConnection:
    """A fake psycopg connection: the counted step-1 query needs `count_ms` (QueryCanceled under a shorter
    statement_timeout), the uncounted one answers at once with two points. Records every statement."""

    def __init__(self, timeout_ms: int, count_ms: int) -> None:
        self.timeout_ms, self.count_ms, self.log = timeout_ms, count_ms, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, stmt):
        text = stmt if isinstance(stmt, str) else stmt.as_string(None)
        self.log.append(text)
        rows = []
        if text.startswith("SET statement_timeout = "):
            self.timeout_ms = int(text.rsplit(" ", 1)[1])
        elif "count(*) OVER ()" in text:
            if self.count_ms > self.timeout_ms:
                raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
            rows = [("point", "N", 1, -71.4, 41.8, 2), ("point", "N", 2, -71.5, 41.7, 2)]
        elif "NULL::bigint AS total" in text:
            rows = [("point", "N", 1, -71.4, 41.8, None), ("point", "N", 2, -71.5, 41.7, None)]
        elif "IN (VALUES" in text:
            rows = [("N", 1, {"landuse": "residential"}, None, None), ("N", 2, {"landuse": "residential"}, None, None)]

        class Cursor:
            async def fetchall(self):
                return rows

            async def fetchone(self):
                return rows[0] if rows else None

        return Cursor()


@pytest.mark.parametrize(
    ("count_timeout_s", "count_ms", "complete", "note"),
    [
        (0, 30_000, False, "too many matches to count in 20 s"),  # off: counting gets the whole 20 s
        (3, 30_000, False, "too many matches to count in 3 s"),  # on: given up after 3 s
        (3, 1_000, True, None),  # on, and the count fits: exact total as before
    ],
)
def test_count_timeout_cuts_the_counting_short(monkeypatch, count_timeout_s, count_ms, complete, note):
    from earthgrep_tools.cache import Cache
    from earthgrep_tools.context import ToolContext

    settings = ToolSettings(
        _env_file=None, redis_url=None, osm_backend="postgis", osm_dsn="postgresql://osm_reader:x@db:5433/osm",
        osm_pg_tag_first_max=0, osm_pg_count_timeout_s=count_timeout_s,
    )  # fmt: skip
    conns = []

    async def connect(dsn, options="", **kw):
        conns.append(SlowCountConnection(int(options.rsplit("=", 1)[1]), count_ms))
        return conns[-1]

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)

    async def go():
        ctx = ToolContext(settings, cache=Cache(None))
        try:
            return await osm_find_postgis(["landuse=residential"], region="US-RI", limit=5, ctx=ctx)
        finally:
            await ctx.aclose()

    res = asyncio.run(go())
    assert res.complete is complete
    assert res.total == 2
    assert len(res.places) == 2
    assert any(note in n for n in res.notes) if note else res.notes == []
    sets = [t for t in conns[0].log if t.startswith("SET statement_timeout")]
    # the short timeout covers the counted query only; everything after it runs with the full 20 s again
    assert sets == ([] if not count_timeout_s else [f"SET statement_timeout = {count_timeout_s * 1000}",
                                                    "SET statement_timeout = 20000"])  # fmt: skip
    assert conns[0].timeout_ms == 20_000


# --- against the local Rhode Island database ---------------------------------------------------------------------


def run_pg(replay_ctx, *calls, **settings):
    """[(tags, kwargs), ...] -> results from the PostGIS backend (Overpass recordings loaded but never needed)."""

    async def go():
        ctx = replay_ctx("osm_ri", osm_backend="postgis", osm_dsn=DSN, **settings)
        out = [await osm_find(tags, ctx=ctx, **kw) for tags, kw in calls]
        assert ctx.transport.calls == []  # nothing went to Overpass
        await ctx.aclose()
        return out

    return asyncio.run(go())


@needs_db
@pytest.mark.postgis
def test_postgis_golf_courses_rhode_island(replay_ctx):
    res, again = run_pg(
        replay_ctx,
        (["leisure=golf_course"], {"region": "US-RI", "limit": 5}),
        (["leisure=golf_course"], {"region": "ri", "limit": 5}),
    )
    assert res.backend == "postgis"
    assert res.endpoint
    assert res.endpoint.startswith("postgis://")
    assert "dev-only" not in res.endpoint  # no password in the result
    assert res.area == "US-RI"
    assert res.complete
    assert res.sampled
    assert res.total > 40
    assert [p.osm_id for p in again.places] == [p.osm_id for p in res.places]  # seeded sample
    for p in res.places:
        assert p.region == "US-RI"
        assert p.tags["leisure"] == "golf_course"
        assert p.kind == "polygon"
        assert p.osm_id.split("/")[0] in ("way", "relation")
        assert p.geometry is not None
        assert shapely.get_num_coordinates(shape(p.geometry)) <= 200
        assert p.area_m2
        assert p.area_m2 > 1e4
    areas = [p.area_m2 or 0 for p in res.places]
    assert areas == sorted(areas, reverse=True)


@needs_db
@pytest.mark.postgis
def test_postgis_points_lines_and_filters(replay_ctx):
    turbines, runways, either, regex, box, conus = run_pg(
        replay_ctx,
        (["power=generator,generator:source=wind"], {"region": "US-RI", "limit": 100}),
        (["aeroway=runway"], {"region": "US-RI", "limit": 100}),
        (["sport=golf|tennis"], {"region": "US-RI", "limit": 100}),
        (["aeroway=aerodrome,name~Airport"], {"region": "US-RI", "limit": 100}),
        (["leisure=golf_course"], {"bbox": [-71.5, 41.7, -71.3, 41.9], "limit": 100}),
        (["landuse=quarry"], {"limit": 3}),
    )
    assert turbines.total >= 10
    assert all(p.kind == "point" and p.osm_type == "node" and p.geometry is None for p in turbines.places)
    assert runways.total >= 5
    assert all(p.kind == "line" and p.osm_type == "way" for p in runways.places)
    assert {p.tags.get("sport") for p in either.places} <= {"golf", "tennis"}
    assert all("Airport" in (p.name or "") for p in regex.places)
    assert 0 < box.total < 56
    for p in box.places:
        assert -71.6 < p.lon < -71.2
    assert conus.area == "CONUS"
    assert conus.complete  # PostGIS scans all of CONUS in one query
    assert len(conus.places) == 3


@needs_db
@pytest.mark.postgis
def test_postgis_tag_first_finds_the_same_places(replay_ctx):
    calls = [
        (["leisure=golf_course"], {"region": "US-RI", "limit": 100}),
        (["leisure=golf_course"], {"bbox": [-71.5, 41.7, -71.3, 41.9], "limit": 100}),
        (["power=generator,generator:source=wind"], {"region": "US-RI", "limit": 100}),
    ]
    tag_first = run_pg(replay_ctx, *calls)  # rare tags: probe passes
    geometry = run_pg(replay_ctx, *calls, osm_pg_tag_first_max=0)  # probe off: geometry index
    for a, b in zip(tag_first, geometry, strict=True):
        assert a.total == b.total
        assert sorted(p.osm_id for p in a.places) == sorted(p.osm_id for p in b.places)


@needs_db
@pytest.mark.postgis
def test_postgis_many_matches_are_sampled(replay_ctx):
    (res,) = run_pg(replay_ctx, (["building"], {"region": "US-RI", "limit": 10}), osm_pg_max_candidates=1000)
    assert res.total > 100_000
    assert res.sampled
    assert len(res.places) == 10
    assert any("sample drawn from 1000" in n for n in res.notes)


@needs_db
@pytest.mark.postgis
def test_postgis_count_timeout_falls_back_to_uncounted(replay_ctx):
    # over 100,000 buildings in Rhode Island cannot be counted and sorted in 1 ms; the uncounted query still answers
    (res,) = run_pg(
        replay_ctx, (["building"], {"region": "US-RI", "limit": 10}), osm_pg_count_timeout_s=0.001,
        osm_pg_max_candidates=1000,
    )  # fmt: skip
    assert not res.complete
    assert len(res.places) == 10
    assert any("too many matches to count in 0.001 s" in n for n in res.notes)


@needs_db
@pytest.mark.postgis
def test_postgis_timeout_is_a_tool_error(replay_ctx):
    with pytest.raises(ToolError, match="timed out"):
        run_pg(replay_ctx, (["building!=yes"], {"region": "US-RI", "limit": 10}), osm_pg_timeout_s=0.001)


@needs_db
@pytest.mark.postgis
def test_postgis_reader_cannot_write():
    assert DSN
    with psycopg.connect(DSN, autocommit=True) as conn:
        for stmt in ("CREATE TABLE eg_should_fail (x int)", "DELETE FROM osm_points WHERE osm_id = 1"):
            with pytest.raises(psycopg.Error, match="read-only transaction"):
                conn.execute(stmt)
        # A session can switch read-only off, but the grants alone still deny writes (separate statements: one
        # multi-statement string would run in a single, still read-only, transaction).
        conn.execute("SET default_transaction_read_only = off")
        for stmt in (
            "UPDATE osm_points SET name = 'x' WHERE osm_id = 1",
            "CREATE TABLE eg_should_fail (x int)",
            "DROP TABLE osm_points",
        ):
            with pytest.raises(psycopg.Error, match=r"permission denied|must be owner"):
                conn.execute(stmt)


@needs_db
@pytest.mark.postgis
def test_postgis_matches_overpass_for_rhode_island(replay_ctx):
    """Same query, both backends: the Overpass answer recorded on 20 Oct 2026 vs the local RI extract."""

    async def go():
        ov_ctx = replay_ctx("osm_ri")
        ov = await osm_find(["leisure=golf_course"], region="US-RI", limit=500, ctx=ov_ctx)
        await ov_ctx.aclose()
        return ov

    ov = asyncio.run(go())
    (pg,) = run_pg(replay_ctx, (["leisure=golf_course"], {"region": "US-RI", "limit": 500}))
    assert ov.backend == "overpass"
    assert pg.backend == "postgis"
    ov_ids = {p.osm_id for p in ov.places}
    pg_ids = {p.osm_id for p in pg.places}
    assert len(ov_ids & pg_ids) / len(ov_ids | pg_ids) > 0.9
    assert abs(ov.total - pg.total) <= max(3, 0.05 * ov.total)
    ov_area = {p.osm_id: p.area_m2 for p in ov.places if p.area_m2}
    for p in pg.places:
        if p.osm_id in ov_area and p.area_m2:
            assert abs(p.area_m2 - ov_area[p.osm_id]) / ov_area[p.osm_id] < 0.01  # spheroid vs ellipsoid area
