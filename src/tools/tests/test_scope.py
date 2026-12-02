"""Scope polygons: geometry (scope_geom) and the OSM resolver's SQL and fetchers (scope_osm) on a fake database."""

import asyncio

import pytest
import shapely
from shapely.geometry import LineString, Point, box

from earthgrep_tools import ToolError
from earthgrep_tools.scope_geom import buffer_m, clip_to_index, combine, finish, geodesic_area_km2
from earthgrep_tools.scope_osm import (
    AdminCandidate,
    admin_sql,
    fetch_admin,
    fetch_theme,
    name_variants,
    padus_sql,
    pick_admin,
    recipe,
    relation_sql,
    theme_sql,
)

CAPE = box(-70.7, 41.5, -69.9, 42.1)  # Cape Cod and the water around it (US-MA)


# ---- geometry --------------------------------------------------------------------------------------------------------


def test_buffer_is_in_metres():
    disk = buffer_m(Point(-71.0, 42.0), 1000)
    assert geodesic_area_km2(disk) == pytest.approx(3.1416, rel=0.02)
    north = buffer_m(Point(25.0, 68.0), 1000)  # Finnish Lapland: still metres, not degrees
    assert geodesic_area_km2(north) == pytest.approx(3.1416, rel=0.02)


def test_buffer_of_a_long_line_goes_region_by_region():
    line = LineString([(-124.0, 40.0), (-70.0, 42.0)])  # ~4,600 km across the US
    band = buffer_m(line, 2000)
    assert geodesic_area_km2(band) == pytest.approx(4 * 4600, rel=0.05)


def test_combine_union_intersect_minus():
    a, b = box(0, 0, 2, 2), box(1, 1, 3, 3)
    assert combine([a, b], "union").area == pytest.approx(7)
    assert combine([a, b], "intersect").area == pytest.approx(1)
    assert combine([a, b], "minus").area == pytest.approx(3)
    assert combine([a], "minus").area == pytest.approx(4)
    assert combine([]).is_empty


def test_lines_need_a_buffer_and_are_buffered_before_combining():
    coast = LineString([(-70.6, 41.6), (-70.0, 41.7)])
    assert combine([coast]).is_empty  # a line has no area
    near_coast = combine([coast], buffer=5000)
    assert geodesic_area_km2(near_coast) == pytest.approx(2 * 5 * 51 + 3.1416 * 25, rel=0.1)
    # "land in Barnstable county within 5 km of the coast": the polygon is not buffered again
    within = combine([CAPE, coast], "intersect", buffer=5000)
    assert within.within(CAPE.buffer(1e-9))


def test_finish_clips_to_the_index_and_measures():
    f = finish(CAPE)
    assert f.regions == ["US-MA"]
    assert 0.1 < f.coverage < 0.8  # most of the box is sea, which the index does not hold
    assert f.full_area_km2 == pytest.approx(geodesic_area_km2(CAPE), rel=1e-3)
    assert f.cells(40) == round(f.area_km2 * 1e6 / 1600)
    assert f.geojson()["type"] in ("Polygon", "MultiPolygon")


def test_finish_outside_the_index():
    f = finish(box(36.0, -2.0, 37.0, -1.0))  # Kenya
    assert f.regions == []
    assert f.coverage == 0
    assert f.area_km2 == 0


def test_finish_simplifies_huge_outlines(monkeypatch):
    from earthgrep_tools import scope_geom

    monkeypatch.setattr(scope_geom, "MAX_VERTICES", 200)
    f = finish(Point(-71.8, 42.3).buffer(0.3, quad_segs=2000))
    assert f.vertices <= 200
    assert f.simplified_deg > 0


def test_clip_reports_every_region_touched():
    _, regions = clip_to_index(box(-73.6, 41.9, -73.3, 42.2))  # NY / MA / CT corner
    assert {"US-MA", "US-NY"} <= set(regions)


# ---- recipes and SQL -------------------------------------------------------------------------------------------------


def test_recipes_differ_by_country():
    assert recipe("national parks", "US").padus == {"designation": ["NP"]}
    assert "protect_class=5" in " ".join(recipe("national_parks", "GB").filters)
    assert any("protection_title" in f for f in recipe("national_parks", "AR").filters)
    assert recipe("national_parks", "DE").filters[0] == "boundary=national_park"
    assert recipe("coastline", None).lines
    with pytest.raises(ToolError, match="themes:"):
        recipe("volcanoes", "US")
    with pytest.raises(ToolError, match="US only"):
        recipe("national_forests", "CA")


def test_name_variants():
    assert name_variants("barnstable  county") == ["barnstable county", "Barnstable County", "barnstable"]
    assert name_variants("Worcester") == ["Worcester", "Worcester County"]


def test_admin_sql_uses_tag_containment_and_the_country():
    q = admin_sql("Barnstable County", "us").as_string(None)
    assert '\'{"boundary": "administrative", "name": "Barnstable County"}\'::jsonb' in q
    assert '"name:en": "Barnstable County"' in q
    assert "r.country = 'US'" in q
    assert "admin_level' <> '2'" in q
    q = admin_sql("Cook County", regions=["US-IL"]).as_string(None)
    assert "r.id = ANY(" in q
    assert "US-IL" in q
    assert "TRUE" in admin_sql("Lyon").as_string(None)


def test_sql_quotes_values():
    q = admin_sql("Prince George's County", "US").as_string(None)
    assert "Prince George''s County" in q
    assert "''" in padus_sql({"designation": ["NP"]}, name="O'Neill").as_string(None)


def test_theme_sql():
    q = theme_sql(recipe("lakes", "FI"), "FI").as_string(None)
    assert 'tags @> \'{"natural": "water"}\'::jsonb' in q
    assert "p.area_m2 >= 100000.0" in q
    assert '"osm_polygons"' in q
    assert "ST_Union" in q
    q = theme_sql(recipe("coastline", None), None, regions=["US-MA"]).as_string(None)
    assert '"osm_lines"' in q
    assert "area_m2" not in q
    with pytest.raises(ToolError):
        theme_sql(recipe("national_parks", "US"), "US")


def test_padus_and_relation_sql():
    q = padus_sql({"designation": ["NP"], "manager": []}, states=["Utah"]).as_string(None)
    assert "'{UT}'" in q  # PAD-US state_nm holds postal codes
    assert padus_sql({}, name="Zion", states=["US-UT", "nv"]).as_string(None).endswith("ANY('{UT,NV}')")
    with pytest.raises(ToolError, match="not a US state"):
        padus_sql({}, name="x", states=["Bavaria"])
    assert '"des_tp" = ANY(' in q
    assert "NP" in q
    assert '"state_nm"' in q
    assert "mang_name" not in q
    with pytest.raises(ToolError):
        padus_sql({})
    assert "osm_id = 122586" in relation_sql(122586).as_string(None)


def test_pick_admin():
    one = AdminCandidate(1, "Barnstable County", "6", 3000.0, "US-MA")
    assert pick_admin([one, AdminCandidate(2, "Barnstable County", "6", 10.0, "US-MA")]) is one
    two = pick_admin([one, AdminCandidate(3, "Barnstable", "8", 160.0, "US-MA")])
    assert isinstance(two, list)
    assert len(two) == 2
    assert "osm_relation 1" in one.label()
    assert pick_admin([]) is None
    city = AdminCandidate(3, "Barnstable", "8", 160.0, "US-MA")
    assert pick_admin([one, city], "Barnstable County, Massachusetts") is one  # the query names the county
    assert isinstance(pick_admin([one, city], "Barnstable, Massachusetts"), list)  # the bare name still asks
    state = AdminCandidate(4, "New York", "4", 141000.0, "US-NY")
    assert isinstance(pick_admin([state, AdminCandidate(5, "New York", "5", 780.0, "US-NY")], "New York"), list)


# ---- fetchers on a fake database -------------------------------------------------------------------------------------


class FakeConn:
    """Answers queries by a substring of their SQL text."""

    def __init__(self, answers: dict[str, list[tuple]]):
        self.answers = answers
        self.seen: list[str] = []

    async def execute(self, query):
        text = query.as_string(None)
        self.seen.append(text)
        rows = next((v for k, v in self.answers.items() if k in text), [])
        return FakeCursor(rows)


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    async def fetchall(self):
        return self.rows

    async def fetchone(self):
        return self.rows[0] if self.rows else None


def test_fetch_admin_one_match():
    conn = FakeConn({
        "ST_PointOnSurface": [("R", 1, "Barnstable County", "6", 3.2e9, "US-MA")],
        "osm_type = 'R' AND p.osm_id = 1": [("Barnstable County", {}, shapely.to_wkb(CAPE))],
    })  # fmt: skip
    part = asyncio.run(fetch_admin(conn, "Barnstable County", "US"))
    assert part.found == 1
    assert part.geometry.equals(CAPE)
    assert "US-MA" in (part.note or "")


def test_fetch_admin_ambiguous_and_missing():
    conn = FakeConn({"ST_PointOnSurface": [("R", 1, "Cook County", "6", 1e9, "US-IL"),
                                           ("R", 2, "Cook County", "6", 1e9, "US-MN")]})  # fmt: skip
    part = asyncio.run(fetch_admin(conn, "Cook County", "US"))
    assert part.geometry is None
    assert len(part.candidates) == 2
    assert asyncio.run(fetch_admin(FakeConn({}), "Atlantis", "US")).found == 0


def test_fetch_admin_named_state_settles_a_border_county():
    # "Escambia County, Florida": the Alabama county touches Florida, so the SQL finds both; the named state decides
    rows = [("R", 1, "Escambia County", "6", 2.4e9, "US-FL"), ("R", 2, "Escambia County", "6", 2.5e9, "US-AL")]
    conn = FakeConn({"ST_PointOnSurface": rows,
                     "osm_type = 'R' AND p.osm_id = 1": [("Escambia County", {}, shapely.to_wkb(CAPE))]})  # fmt: skip
    part = asyncio.run(fetch_admin(conn, "Escambia County", "US", ["US-FL"]))
    assert part.found == 1
    assert "US-FL" in (part.note or "")
    # no state named, or a state none of them lies in: still ask
    assert len(asyncio.run(fetch_admin(conn, "Escambia County", "US")).candidates) == 2
    assert len(asyncio.run(fetch_admin(conn, "Escambia County", "US", ["US-GA"])).candidates) == 2


def test_fetch_theme_osm_and_padus():
    conn = FakeConn({'"osm_polygons"': [(3, shapely.to_wkb(CAPE))], '"padus"': [(63, shapely.to_wkb(CAPE))]})
    osm = asyncio.run(fetch_theme(conn, "national_parks", "DE"))
    assert osm.found == 3
    assert osm.geometry is not None
    us = asyncio.run(fetch_theme(conn, "national_parks", "US"))
    assert us.found == 63
    assert "63" in (us.note or "")
    none = asyncio.run(fetch_theme(FakeConn({'"osm_polygons"': [(0, None)]}), "islands", "NL"))
    assert none.found == 0
    assert none.geometry is None


def test_lean_drops_slivers_and_pinholes():
    from shapely.geometry import MultiPolygon, Polygon

    from earthgrep_tools.scope_geom import lean

    big = box(-71.9, 42.2, -71.5, 42.5)
    pinhole = box(-71.70, 42.30, -71.7001, 42.3001)  # ~100 m²: no whole cell
    holed = Polygon(big.exterior, [pinhole.exterior])
    sliver = box(-71.3, 42.3, -71.2999, 42.3002)  # ~180 m²
    geom, dropped, km2 = lean(MultiPolygon([holed, sliver]), 40)
    assert dropped == 1
    assert 0 < km2 < 0.001
    assert geom.geom_type == "Polygon"
    assert len(geom.interiors) == 0
    f = finish(MultiPolygon([holed, sliver, box(-71.4, 42.2, -71.3, 42.3)]), 40)
    assert f.parts == 2
    assert f.dropped_parts == 1
    assert finish(big).dropped_parts == 0  # without a resolution nothing is dropped


# ---- whole-region outlines for the map -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("regions", "km2"), [(["US-TX"], 690_000), (["BE", "NL"], 72_000), (["US-RI"], 2_800), (["CH"], 41_000)]
)
def test_outlines_match_the_regions(regions, km2):
    from shapely.geometry import shape

    from earthgrep_tools.region_outlines import outline

    g = shape(outline(regions))
    assert g.is_valid
    assert geodesic_area_km2(g) == pytest.approx(km2, rel=0.12)


def test_outline_of_big_scopes_stays_small_and_fast():
    import json
    import time

    from shapely.geometry import shape

    from earthgrep_tools import aliases
    from earthgrep_tools.region_outlines import _outline, outline

    us_eu = aliases.compact(["US", *aliases.resolve("Europe").regions])
    t = time.perf_counter()
    g = outline(us_eu)
    assert time.perf_counter() - t < 1.0
    assert len(json.dumps(g)) < 200_000
    assert outline(us_eu) is g  # cached per set of regions
    assert _outline.cache_info().hits >= 1
    assert shape(g).is_valid


def test_outline_without_an_area_and_across_the_antimeridian():
    from shapely.geometry import shape

    from earthgrep_tools.region_outlines import outline

    assert outline(["ALL"]) is None
    assert outline([]) is None
    w, _, e, _ = shape(outline(["US-AK"])).bounds  # the Near Islands (east of 180) would span the whole world
    assert w < -150
    assert e < -120
