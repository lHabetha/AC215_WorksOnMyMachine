"""Imagery of a year (imagery_chip(year=...)): the router's rules, NAIP campaigns from STAC, Esri Wayback releases by
their real capture date, Sentinel-2 of the calendar year. Offline on mocked services; live: test_network.py."""

import asyncio
import json
import re
from datetime import date

import httpx
import numpy as np
import pytest

from earthgrep_tools import ToolError, esri, imagery, imagery_chip, sentinel2, sources
from earthgrep_tools.models import Chip, encode_rgb, in_year_window, year_window

SEDAN = (-116.0465, 37.177)


def chip(name: str, captured: date | None) -> Chip:
    return Chip(chip_id=f"{name}-id", lon=0.0, lat=0.0, size_m=400.0, px=64, gsd_m=6.25, source=name,
                png_bytes=b"png", coverage=1.0, captured=captured)  # fmt: skip


def test_year_window():
    assert year_window(2019) == (date(2018, 1, 1), date(2020, 12, 31))
    assert in_year_window(date(2018, 1, 1), 2019)
    assert in_year_window(date(2020, 12, 31), 2019)
    assert not in_year_window(date(2017, 12, 31), 2019)
    assert not in_year_window(None, 2019)


def run_router(monkeypatch, mock_ctx, spec: dict, year: int | None) -> tuple[Chip, list[str]]:
    """spec: name -> (today's captured, the year source's captured or None for no year source)."""
    calls: list[str] = []

    def make(k, name, captured, year_captured):
        async def fetch(ctx, lon, lat, size_m, px):
            calls.append(f"{name}")
            return chip(name, captured)

        async def fetch_year(ctx, lon, lat, size_m, px, y):
            calls.append(f"{name}:{y}")
            return chip(name, year_captured)

        return sources.Source(name, None, float(k), fetch, fetch_year if year_captured else None)

    fakes = {n: make(k, n, c, yc) for k, (n, (c, yc)) in enumerate(spec.items())}
    monkeypatch.setattr(sources, "SOURCES", fakes)

    async def go():
        ctx = mock_ctx(lambda r: None, imagery_sources=",".join(spec))
        try:
            return await imagery_chip(10.0, 50.0, size_m=400, px=64, ctx=ctx, year=year)
        finally:
            await ctx.aclose()

    return asyncio.run(go()), calls


def test_a_year_tries_only_dated_sources_and_keeps_the_window(monkeypatch, mock_ctx):
    spec = {
        "aerial": (date(2025, 5, 1), None),  # no year source: skipped
        "naip": (date(2023, 7, 1), date(2016, 8, 3)),  # its year chip is outside 2018-2020: not taken
        "s2": (date(2026, 9, 1), date(2019, 7, 1)),
    }
    c, calls = run_router(monkeypatch, mock_ctx, spec, 2019)
    assert (c.source, c.captured) == ("s2", date(2019, 7, 1))
    assert calls == ["naip:2019", "s2:2019"]


def test_no_year_is_todays_router(monkeypatch, mock_ctx):
    spec = {"aerial": (date(2025, 5, 1), None), "s2": (date(2026, 9, 1), date(2019, 7, 1))}
    c, calls = run_router(monkeypatch, mock_ctx, spec, None)
    assert (c.source, calls) == ("aerial", ["aerial"])


def test_a_year_without_dated_imagery_says_so(monkeypatch, mock_ctx):
    c, _ = run_router(monkeypatch, mock_ctx, {"aerial": (date(2025, 5, 1), None)}, 2019)
    assert not c.ok
    assert "dated images from around 2019" in (c.reason or "")


def test_year_is_validated(mock_ctx):
    async def go():
        ctx = mock_ctx(lambda r: None)
        try:
            await imagery_chip(10.0, 50.0, ctx=ctx, year=1999)
        finally:
            await ctx.aclose()

    with pytest.raises(ToolError, match="year must be"):
        asyncio.run(go())


# ---- NAIP: campaigns from the STAC API --------------------------------------------------------------------------


def stac_feature(item_id: str, day: str, gsd: float = 0.6) -> dict:
    return {
        "id": item_id, "bbox": [-71.82, 42.24, -71.74, 42.32],
        "properties": {"datetime": f"{day}T00:00:00Z", "proj:epsg": 26919, "gsd": gsd},
        "assets": {"image": {"href": f"https://example.invalid/{item_id}.tif"}},
    }  # fmt: skip


def test_naip_stac_items_nearest_campaign_first():
    fc = {"features": [
        stac_feature("ma_m_4207142_se_19_060_20211019", "2021-10-19"),
        stac_feature("ma_m_4207142_se_19_060_20181107_20190206", "2018-11-07"),
        stac_feature("ma_m_4207142_se_19_.6_20160803_20160928", "2016-08-03", 0.6000000000000023),
        stac_feature("ma_m_4207142_se_19_1_20140721_20140923", "2014-07-21", 1.0),
        {"id": "broken", "properties": {}, "assets": {}},
    ]}  # fmt: skip
    items = imagery._stac_items(fc, 2017)
    assert [i.captured.year for i in items] == [2018, 2016]  # both a year off, newest first; 2014 and 2021 out
    assert items[1].res == 0.6
    assert items[1].epsg == 26919
    assert [i.captured.year for i in imagery._stac_items(fc, 2016)] == [2016]


def test_naip_year_chip_searches_the_window_and_reads_the_item(monkeypatch, mock_ctx):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/api/stac/v1/search")
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"features": [stac_feature("ma_m_x_060_20180711", "2018-07-11")]})

    async def read(ctx, items, merc, px):
        a = np.zeros((px, px, 4), np.uint8)
        a[..., :3], a[..., 3] = 90, 255
        return [a for _ in items]

    monkeypatch.setattr(imagery, "_read_items", read)

    async def go():
        ctx = mock_ctx(handler)
        try:
            c = await imagery.naip_chip(ctx, -71.78, 42.28, 400, 64, year=2019)
            again = await imagery.naip_chip(ctx, -71.78, 42.28, 400, 64, year=2019)
            return c, again
        finally:
            await ctx.aclose()

    c, again = asyncio.run(go())
    assert c.ok
    assert c.captured == date(2018, 7, 11)
    assert c.items == ["ma_m_x_060_20180711"]
    assert again.chip_id == c.chip_id
    assert len(seen) == 1
    assert seen[0]["datetime"] == "2018-01-01T00:00:00Z/2020-12-31T23:59:59Z"
    assert seen[0]["collections"] == ["naip"]


# ---- Esri Wayback --------------------------------------------------------------------------------------------------

TILES = "https://wayback.example/tile"
META = "https://metadata.example"
# release number -> (release day, photo date at the point by metadata layer: {layer: yyyymmdd})
RELEASES = {
    10: ("2014-02-20", 20110408),
    200: ("2016-06-01", 20110408),
    31: ("2017-01-11", 20110408),  # the "2017" release with a 2011 photo (as near Worcester)
    400: ("2018-06-06", 20170504),
    55: ("2019-05-01", 20170504),
    600: ("2021-01-13", 20190403),
    70: ("2023-01-11", 20210629),
}


def config() -> dict:
    return {
        str(n): {"itemTitle": f"World Imagery (Wayback {day})", "itemURL": f"{TILES}/{n}/{{level}}/{{row}}/{{col}}",
                 "metadataLayerUrl": f"{META}/World_Imagery_Metadata_{n}/MapServer"}
        for n, (day, _) in RELEASES.items()
    } | {"bad": {"itemTitle": "no date"}}  # fmt: skip


def wayback(queries: list[int], tiles: list[int]):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("waybackconfig.json"):
            return httpx.Response(200, json=config())
        if m := re.search(r"Metadata_(\d+)/MapServer/(\d+)/query", url):
            n = int(m[1])
            queries.append(n)
            assert request.url.params["outFields"] == "SRC_DATE"
            return httpx.Response(200, json={"features": [{"attributes": {"SRC_DATE": RELEASES[n][1]}}]})
        if m := re.search(r"/tile/(\d+)/(\d+)/", url):
            tiles.append(int(m[1]))
            rgb = np.random.default_rng(int(m[2])).integers(40, 200, (256, 256, 3), dtype=np.uint8)
            return httpx.Response(200, content=encode_rgb(rgb))
        raise AssertionError(url)

    return handler


def test_parse_releases_oldest_first():
    rels = esri.parse_releases(config())
    assert [r.num for r in rels] == [10, 200, 31, 400, 55, 600, 70]
    assert rels[2].tiles == f"{TILES}/31"
    assert rels[2].day == date(2017, 1, 11)
    assert esri.metadata_layer(18) == 5
    assert esri.metadata_layer(17) == 6
    assert esri.metadata_layer(3) == 13


# 2017: the 2017-05-04 photo is in releases 400 and 55: a tie, the newer release. 2020: release 70 (2023) is not a
# candidate for 2020 (quarters of 2020-21, halves of 2022), so the Apr 2019 photo of release 600 is the closest asked.
@pytest.mark.parametrize(("year", "num", "photo"), [(2017, 55, date(2017, 5, 4)), (2020, 600, date(2019, 4, 3)),
                                                   (2019, 600, date(2019, 4, 3)),
                                                   (2022, 70, date(2021, 6, 29)), (2015, None, None)])  # fmt: skip
def test_wayback_picks_the_release_by_its_photo_date(mock_ctx, year, num, photo):
    queries: list[int] = []
    tiles: list[int] = []

    async def go():
        ctx = mock_ctx(wayback(queries, tiles), imagery_sources="esri", check_esri=True)
        try:
            return await esri.wayback_chip(ctx, *SEDAN, 400, 64, year)
        finally:
            await ctx.aclose()

    c = asyncio.run(go())
    if num is None:  # no release has a photo from 2014-2016 here
        assert not c.ok
        assert "2014-2016" in (c.reason or "")
        assert not tiles
        return
    assert c.ok
    assert c.captured == photo
    assert c.source == "esri"
    assert set(tiles) == {num}
    assert c.items[0].startswith("Wayback")
    assert f"release {num}" in c.items[0]
    assert len(queries) <= 10  # the candidates, not every release
    assert c.attribution.startswith("Imagery: Esri World Imagery Wayback, release ")  # not the live World Imagery one
    assert "Vantor" not in c.attribution


def test_router_year_uses_wayback_only_with_the_esri_setting(mock_ctx):
    async def go(on: bool):
        ctx = mock_ctx(wayback([], []), imagery_sources="esri", check_esri=on)
        try:
            return await imagery_chip(*SEDAN, size_m=400, px=64, ctx=ctx, year=2017)
        finally:
            await ctx.aclose()

    assert asyncio.run(go(True)).captured == date(2017, 5, 4)
    assert not asyncio.run(go(False)).ok


# ---- Sentinel-2 -----------------------------------------------------------------------------------------------------


def test_sentinel2_year_searches_the_calendar_year_least_cloud_first():
    body = sentinel2.search_body((11.0, 48.0, 11.1, 48.1), date(2018, 1, 1), 20, end=date(2018, 12, 31))
    assert body["datetime"] == "2018-01-01T00:00:00Z/2018-12-31T23:59:59Z"
    assert body["sortby"] == [{"field": "properties.eo:cloud_cover", "direction": "asc"}]
    now = sentinel2.search_body((11.0, 48.0, 11.1, 48.1), date(2025, 4, 1), 20)
    assert now["datetime"] == "2025-04-01T00:00:00Z/.."  # without a year: as before


def test_sentinel2_year_prefers_midsummer_within_a_cloud_bucket():
    box = (11.0, 48.0, 11.1, 48.1)
    mk = lambda i, d, cloud: sentinel2.S2Item(i, "x", (10.0, 47.0, 12.0, 49.0), d, 32632, cloud)  # noqa: E731
    items = [mk("dec", date(2018, 12, 20), 1.0), mk("jul", date(2018, 7, 3), 3.0), mk("cloudy", date(2018, 7, 1), 9)]
    assert [i.id for i in sentinel2.rank(items, box, near=date(2018, 7, 1))] == ["jul", "dec", "cloudy"]
    assert [i.id for i in sentinel2.rank(items, box)] == ["dec", "jul", "cloudy"]  # without a year: newest
