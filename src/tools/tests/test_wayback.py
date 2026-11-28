"""Esri Wayback (esri.py): the release rule shared with the frontend (lib/wayback.ts), candidates asked at once with a
metadata cache shared within ~100 m, and the guards when Esri is slow (short timeout, no rate-limit wait, breaker)."""

import asyncio
import re
from datetime import date

import httpx
import numpy as np
import pytest

from earthgrep_tools import esri, get_chip, imagery_chip, sources
from earthgrep_tools.models import Chip, encode_rgb

# The frontend's test data (src/frontend/src/lib/wayback.test.ts): every Wayback release's date, and the photo each
# shows near Worcester, MA (42.27, -71.80, zoom 16), read from each release's metadata service on 5 Nov 2026.
RELEASE_DATES = (  # noqa: SIM905 (the frontend's string, as it is there)
    "2014-02-20 2014-03-26 2014-04-30 2014-05-14 2014-06-11 2014-06-25 2014-07-02 2014-07-30 2014-09-17 2014-10-01 "
    "2014-10-29 2014-11-12 2014-12-03 2014-12-18 2014-12-30 2015-01-21 2015-02-18 2015-03-18 2015-03-25 2015-04-15 "
    "2015-04-30 2015-05-13 2015-06-24 2015-07-08 2015-08-19 2015-09-02 2015-09-16 2015-09-30 2015-10-14 2015-10-28 "
    "2015-11-18 2015-12-16 2016-01-13 2016-02-04 2016-02-17 2016-03-02 2016-03-16 2016-04-20 2016-04-28 2016-05-11 "
    "2016-06-13 2016-07-06 2016-07-20 2016-08-11 2016-08-31 2016-09-14 2016-10-12 2016-10-25 2016-11-16 2016-12-07 "
    "2016-12-20 2017-01-11 2017-01-25 2017-02-08 2017-02-27 2017-03-15 2017-03-29 2017-04-19 2017-05-03 2017-05-17 "
    "2017-05-31 2017-06-14 2017-06-27 2017-07-14 2017-08-10 2017-08-30 2017-09-13 2017-10-04 2017-10-25 2017-11-16 "
    "2018-01-08 2018-01-18 2018-01-31 2018-02-23 2018-03-14 2018-03-28 2018-04-11 2018-04-25 2018-05-16 2018-06-06 "
    "2018-06-27 2018-07-25 2018-08-15 2018-09-06 2018-09-26 2018-10-17 2018-11-07 2018-11-29 2018-12-14 2019-01-09 "
    "2019-01-31 2019-02-21 2019-03-13 2019-04-03 2019-04-24 2019-05-15 2019-06-05 2019-06-26 2019-07-17 2019-08-07 "
    "2019-08-28 2019-09-18 2019-10-09 2019-10-30 2019-12-12 2020-01-08 2020-01-30 2020-02-20 2020-03-23 2020-04-08 "
    "2020-04-29 2020-05-20 2020-06-10 2020-07-01 2020-07-22 2020-08-12 2020-09-02 2020-09-23 2020-10-14 2020-11-18 "
    "2020-12-16 2021-01-13 2021-02-24 2021-03-17 2021-04-08 2021-04-28 2021-05-19 2021-06-09 2021-06-30 2021-07-21 "
    "2021-08-11 2021-09-01 2021-09-28 2021-10-13 2021-11-03 2021-11-30 2021-12-21 2022-01-12 2022-02-02 2022-02-24 "
    "2022-03-16 2022-04-06 2022-04-27 2022-05-18 2022-06-08 2022-06-29 2022-07-21 2022-08-10 2022-08-31 2022-09-21 "
    "2022-10-12 2022-11-02 2022-12-14 2023-01-11 2023-02-23 2023-03-15 2023-04-05 2023-05-03 2023-06-13 2023-06-29 "
    "2023-08-10 2023-08-31 2023-10-11 2023-11-01 2023-12-07 2024-01-18 2024-02-08 2024-03-07 2024-03-28 2024-05-09 "
    "2024-06-06 2024-06-27 2024-08-15 2024-09-19 2024-10-10 2024-11-18 2024-12-12 2025-01-30 2025-02-27 2025-03-27 "
    "2025-04-24 2025-05-29 2025-06-26 2025-07-31 2025-09-04 2025-09-25 2025-10-23 2025-11-20 2025-12-18 2026-01-29 "
    "2026-02-26 2026-03-26 2026-04-30 2026-05-28 2026-06-30 2026-08-05 2026-09-24 2026-10-29"
).split()
WORCESTER = [  # (the release from which each photo is shown, the photo's capture day)
    ("2014-02-20", "2011-04-08"), ("2015-07-08", "2014-07-21"), ("2017-02-08", "2016-08-03"),
    ("2018-01-08", "2016-03-30"), ("2018-06-06", "2017-05-04"), ("2019-06-05", "2018-10-16"),
    ("2020-07-01", "2019-04-03"), ("2022-02-24", "2021-06-29"), ("2024-03-07", "2023-07-12"),
    ("2025-04-24", "2024-10-08"), ("2026-03-26", "2025-08-30"), ("2026-08-05", "2025-03-18"),
]  # fmt: skip
RELS = [
    esri.Release(n, date.fromisoformat(d), f"https://tiles.example/{n}", f"https://meta.example/r{n}")
    for n, d in enumerate(RELEASE_DATES, start=1000)
]
SPOT = (-71.8, 42.27)


def photo_on(day: date) -> date:
    return date.fromisoformat([p for since, p in WORCESTER if date.fromisoformat(since) <= day][-1])


def pick(year: int) -> tuple[esri.Release, date] | None:
    return esri.closest(year, [(r, photo_on(r.day)) for r in esri.candidates(RELS, year)])


def test_candidates_are_the_frontends():
    # the same lists as wayback.test.ts "asks the first release of each quarter ..."
    assert [r.day.isoformat() for r in esri.candidates(RELS, 2017)] == [
        "2017-01-11", "2017-04-19", "2017-07-14", "2017-10-04", "2018-01-08", "2018-04-11", "2018-07-25", "2018-10-17",
        "2019-01-09", "2019-07-17",
    ]  # fmt: skip
    assert [r.day.isoformat() for r in esri.candidates(RELS, 2024)] == [
        "2024-01-18", "2024-05-09", "2024-08-15", "2024-10-10", "2025-01-30", "2025-04-24", "2025-07-31", "2025-10-23",
        "2026-01-29", "2026-08-05",
    ]  # fmt: skip
    assert esri.candidates(RELS[:5], 2017) == []


@pytest.mark.parametrize(
    ("year", "release", "photo"),
    [(2017, "2019-01-09", "2017-05-04"), (2018, None, "2018-10-16"), (2019, None, "2019-04-03"),
     (2020, None, "2021-06-29"), (2022, None, "2021-06-29"), (2023, None, "2023-07-12"), (2024, None, "2024-10-08")],
)  # fmt: skip
def test_picks_the_frontends_release(year, release, photo):
    """The same picks as wayback.test.ts "closest (year -> release)": closest to 1 July, ties to the newer release."""
    got = pick(year)
    assert got is not None
    assert got[1] == date.fromisoformat(photo)
    if release:
        assert got[0].day == date.fromisoformat(release)


def test_closest_window_and_ties():
    r_old, r_new = RELS[100], RELS[120]
    assert esri.closest(2017, [(r_old, date(2015, 12, 31))]) is None
    assert esri.closest(2017, [(r_old, date(2016, 1, 1))]) == (r_old, date(2016, 1, 1))
    assert esri.closest(2017, [(r_old, date(2018, 12, 31))]) is not None
    assert esri.closest(2017, [(r_old, date(2019, 1, 1)), (r_new, None)]) is None
    same = date(2017, 3, 1)
    assert esri.closest(2017, [(r_new, same), (r_old, same)]) == (r_new, same)  # a tie: the newer release
    # 1 July is the middle: 30 June and 2 July are a tie, broken by the release
    assert esri.closest(2017, [(r_new, date(2017, 6, 30)), (r_old, date(2017, 7, 2))])[0] == r_new
    assert esri.closest(2017, [(r_old, date(2017, 6, 30)), (r_new, date(2017, 9, 1))])[1] == date(2017, 6, 30)


# ---- on a fake Esri --------------------------------------------------------------------------------------------------


def config() -> dict:
    return {
        str(r.num): {"itemTitle": f"World Imagery (Wayback {r.day})", "itemURL": f"{r.tiles}/{{level}}/{{row}}/{{col}}",
                     "metadataLayerUrl": r.metadata}
        for r in RELS
    }  # fmt: skip


class FakeEsri:
    """Config, metadata (Worcester's photos; `fail` decides which answer an error) and tiles; counts what was asked."""

    def __init__(self, fail=None, delay_s: float = 0.0, photo=None):
        self.fail = fail or (lambda num: None)
        self.delay_s = delay_s
        self.photo = photo or photo_on  # release day -> the photo's capture day
        self.meta: list[httpx.Request] = []
        self.tiles = 0
        self.in_flight = self.max_in_flight = 0

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("waybackconfig.json"):
            return httpx.Response(200, json=config())
        if m := re.search(r"meta\.example/r(\d+)/(\d+)/query", url):
            self.meta.append(request)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            try:
                await asyncio.sleep(self.delay_s)
                bad = self.fail(int(m[1]))
                if bad == "timeout":
                    raise httpx.ReadTimeout("slow", request=request)
                if bad is not None:
                    return httpx.Response(bad, text="Too Many Requests")
                rel = next(r for r in RELS if r.num == int(m[1]))
                day = int(self.photo(rel.day).strftime("%Y%m%d"))
                return httpx.Response(200, json={"features": [{"attributes": {"SRC_DATE": day}}]})
            finally:
                self.in_flight -= 1
        if re.search(r"tiles\.example/\d+/\d+/", url):
            self.tiles += 1
            rgb = np.random.default_rng(self.tiles).integers(40, 200, (256, 256, 3), dtype=np.uint8)
            return httpx.Response(200, content=encode_rgb(rgb))
        raise AssertionError(url)


def chip_of(mock_ctx, fake, *points, year=2017, **kw):
    async def go():
        ctx = mock_ctx(fake, imagery_sources="esri", check_esri=True, **kw)
        try:
            out = []
            for lon, lat in points:
                try:
                    out.append(await esri.wayback_chip(ctx, lon, lat, 400, 64, year))
                except esri.WaybackUnavailable as e:
                    out.append(e)
            return out
        finally:
            await ctx.aclose()

    return asyncio.run(go())


def test_candidates_asked_at_once_outside_the_tile_semaphore(mock_ctx):
    fake = FakeEsri(delay_s=0.05)
    (c,) = chip_of(mock_ctx, fake, SPOT, esri_max_concurrency=1)
    assert c.ok
    assert c.captured == date(2017, 5, 4)
    assert c.items[0].startswith("Wayback 2019-01-09 ")  # the same release the frontend shows
    assert len(fake.meta) == 10
    assert fake.max_in_flight == 10  # in parallel, although the tiles may use only one connection


def test_metadata_is_shared_within_100_m_and_uses_the_short_timeout(mock_ctx):
    fake = FakeEsri()
    a, b = chip_of(mock_ctx, fake, (-71.8002, 42.2701), (-71.7998, 42.2699), wayback_metadata_timeout_s=3.5)
    assert a.ok
    assert b.ok
    assert a.chip_id != b.chip_id
    assert len(fake.meta) == 10  # the second chip, ~35 m away, asks nothing
    assert {r.url.params["geometry"] for r in fake.meta} == {"-71.80000,42.27000"}  # as the frontend asks
    assert {r.extensions["timeout"]["read"] for r in fake.meta} == {3.5}


@pytest.mark.parametrize("bad", [429, 503, "timeout"])
def test_a_failed_metadata_query_falls_back_without_waiting(monkeypatch, mock_ctx, bad):
    """429 included: Wayback's metadata is "source failed", never a rate limit the caller waits for."""

    async def s2(ctx, lon, lat, size_m, px, year):
        return Chip(chip_id="s2", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, source="sentinel2",
                    png_bytes=b"x", coverage=1.0, captured=date(year, 7, 1))  # fmt: skip

    s = sources.SOURCES["sentinel2"]
    monkeypatch.setitem(sources.SOURCES, "sentinel2", sources.Source("sentinel2", s.areas, s.gsd_m, s.fetch, s2))
    fake = FakeEsri(fail=lambda num: bad)
    slept: list[float] = []

    async def go():
        ctx = mock_ctx(fake, imagery_sources="esri,sentinel2", check_esri=True)

        async def sleep(t: float) -> None:
            slept.append(t)

        ctx.sleep = sleep
        try:
            return await imagery_chip(*SPOT, size_m=400, px=64, ctx=ctx, year=2017)
        finally:
            await ctx.aclose()

    assert asyncio.run(go()).source == "sentinel2"
    assert len(fake.meta) == 10  # one attempt per release, no retries
    assert not slept


def test_breaker_skips_wayback_after_failures_in_a_row(mock_ctx):
    fake = FakeEsri(fail=lambda num: "timeout")
    first, second = chip_of(mock_ctx, fake, SPOT, (-71.5, 42.1), wayback_breaker_failures=5)
    assert isinstance(first, esri.WaybackUnavailable)
    assert isinstance(second, esri.WaybackUnavailable)
    assert "skipped" in str(second)
    assert not sources._RATE_LIMITED.search(str(first))
    assert len(fake.meta) == 10  # the second chip asked nothing
    assert esri.BREAKER.is_open()
    esri.BREAKER.until = 0.0  # the cool-down is over: asked again; a success closes it
    fake.fail = lambda num: None
    (third,) = chip_of(mock_ctx, fake, SPOT)
    assert third.ok
    assert esri.BREAKER.failed == 0


def test_some_releases_not_answering(mock_ctx):
    # The 2019-01-09 release times out: the same 2017 photo from the 2018-10-17 release, as the frontend does.
    slow = next(r.num for r in RELS if r.day == date(2019, 1, 9))
    fake = FakeEsri(fail=lambda num: "timeout" if num == slow else None)
    (c,) = chip_of(mock_ctx, fake, SPOT)
    assert c.ok
    assert c.items[0].startswith("Wayback 2018-10-17 ")
    assert c.captured == date(2017, 5, 4)


def test_no_photo_among_the_answers_is_a_failure_not_a_cached_none(mock_ctx):
    # Only the release with a 2014 photo answers: "no photo here" could be wrong, so nothing is cached for a day.
    good = {r.num for r in esri.candidates(RELS, 2017) if photo_on(r.day).year < 2016}
    assert len(good) == 1
    fake = FakeEsri(fail=lambda num: None if num in good else 503)

    async def go():
        ctx = mock_ctx(fake, imagery_sources="esri", check_esri=True, wayback_breaker_failures=50)
        try:
            with pytest.raises(esri.WaybackUnavailable):
                await esri.wayback_chip(ctx, *SPOT, 400, 64, 2017)
            return await get_chip(esri.key_hash("wayback", *SPOT, 400.0, 64, 2017), ctx)
        finally:
            await ctx.aclose()

    assert asyncio.run(go()) is None


# ---- faster Wayback (off by default): a few releases first, and the Sentinel-2 race ----------------------------------


def test_first_round_is_the_newest_and_those_about_a_year_later():
    days = [str(r.day) for r in esri.first_round(esri.candidates(RELS, 2017), 2017, 3)]
    assert days == ["2018-04-11", "2018-07-25", "2019-07-17"]  # 1 Jul 2018 +- the nearest two, and the newest
    assert esri.first_round(esri.candidates(RELS, 2017), 2017, 0) == esri.candidates(RELS, 2017)  # off: all


def test_first_releases_finds_the_same_photo_with_three_lookups(mock_ctx):
    fake = FakeEsri()
    (c,) = chip_of(mock_ctx, fake, SPOT, wayback_first_releases=3)
    assert c.ok
    assert c.captured == date(2017, 5, 4)  # the photo the frontend's rule picks, from an earlier release
    assert c.items[0].startswith("Wayback 2018-07-25 ")
    assert len(fake.meta) == 3


def test_first_releases_stops_when_the_newest_photo_is_too_old(mock_ctx):
    fake = FakeEsri(photo=lambda day: date(2010, 6, 1))
    (e,) = chip_of(mock_ctx, fake, SPOT, wayback_first_releases=3)
    assert isinstance(e, esri.WaybackUnavailable)  # the router falls back; nothing cached
    assert "2010-06-01" in str(e)
    assert len(fake.meta) == 3  # the older releases are not asked
    assert not esri.BREAKER.failed  # an answer, not a failure


def test_first_releases_asks_the_rest_when_needed(mock_ctx):
    photos = {date(2019, 7, 17): date(2019, 3, 1), date(2017, 10, 4): date(2017, 6, 1)}  # newest: too new, not old
    fake = FakeEsri(photo=lambda day: photos.get(day, date(2014, 1, 1)))
    (c,) = chip_of(mock_ctx, fake, SPOT, wayback_first_releases=3)
    assert c.ok
    assert c.captured == date(2017, 6, 1)
    assert len(fake.meta) == 10


def race(monkeypatch, mock_ctx, esri_fetch, race_s=0.05):
    """imagery_chip for 2017 with fakes for both sources' year fetches; returns (chip, call counts)."""
    calls = {"s2": 0, "s2_done": 0, "esri_cancelled": 0}

    async def s2(ctx, lon, lat, size_m, px, year):
        calls["s2"] += 1
        await asyncio.sleep(0.01)
        calls["s2_done"] += 1
        return Chip(chip_id="s2", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, source="sentinel2",
                    png_bytes=b"x", coverage=1.0, captured=date(year, 7, 1))  # fmt: skip

    async def wb(ctx, lon, lat, size_m, px, year):
        try:
            return await esri_fetch(lon, lat, size_m, px, year)
        except asyncio.CancelledError:
            calls["esri_cancelled"] += 1
            raise

    for name, fn in (("sentinel2", s2), ("esri", wb)):
        s = sources.SOURCES[name]
        monkeypatch.setitem(sources.SOURCES, name, sources.Source(name, s.areas, s.gsd_m, s.fetch, fn))

    async def go():
        ctx = mock_ctx(FakeEsri(), imagery_sources="esri,sentinel2", check_esri=True, imagery_year_race_s=race_s)
        try:
            c = await imagery_chip(*SPOT, size_m=400, px=64, ctx=ctx, year=2017)
            await asyncio.sleep(0.05)  # let a cancelled fetch finish cancelling
            return c
        finally:
            await ctx.aclose()

    return asyncio.run(go()), calls


def wayback_chip(lon, lat, size_m, px, year):
    return Chip(chip_id="wb", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, source="esri",
                png_bytes=b"x", coverage=1.0, captured=date(year, 5, 4))  # fmt: skip


def test_race_slow_wayback_gives_the_sentinel2_chip_already_under_way(monkeypatch, mock_ctx):
    async def slow(*a):
        await asyncio.sleep(5)
        return wayback_chip(*a)

    c, calls = race(monkeypatch, mock_ctx, slow)
    assert c.source == "sentinel2"
    assert calls["s2"] == 1  # started with Wayback, not again on its own turn
    assert calls["esri_cancelled"] == 1


def test_race_fast_wayback_wins_and_sentinel2_is_cancelled(monkeypatch, mock_ctx):
    async def fast(*a):
        return wayback_chip(*a)

    c, calls = race(monkeypatch, mock_ctx, fast)
    assert c.source == "esri"
    assert calls["s2_done"] == 0


def test_race_wayback_failing_fast_uses_the_raced_chip(monkeypatch, mock_ctx):
    async def fails(*a):
        raise esri.WaybackUnavailable("none of the 10 releases' metadata answered")

    c, calls = race(monkeypatch, mock_ctx, fails)
    assert c.source == "sentinel2"
    assert calls["s2"] == 1


def test_race_off_by_default(monkeypatch, mock_ctx):
    async def slowish(*a):
        await asyncio.sleep(0.2)
        return wayback_chip(*a)

    c, calls = race(monkeypatch, mock_ctx, slowish, race_s=0)
    assert c.source == "esri"  # waited for, as before
    assert calls["s2"] == 0
