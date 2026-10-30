"""The imagery router (sources.py): which sources a point gets, in which order, and the fall-through rules."""

import asyncio

import pytest

from earthgrep_tools import ToolError, imagery_chip, sources
from earthgrep_tools.models import Chip
from earthgrep_tools.settings import ToolSettings


def chip(name: str, coverage: float | None) -> Chip:
    """coverage None -> a chip without imagery."""
    base = dict(chip_id=f"{name}-id", lon=0.0, lat=0.0, size_m=400.0, px=64, gsd_m=6.25, source=name)
    if coverage is None:
        return Chip(**base, reason=f"no {name} here")
    return Chip(**base, png_bytes=b"png", coverage=coverage)


@pytest.fixture
def fake_sources(monkeypatch):
    """fake_sources({"a": 0.3 | None | ToolError, ...}) -> list of calls; sources in that order, sharpest first."""

    def install(spec: dict) -> list[str]:
        calls: list[str] = []

        def make(name, result):
            async def fetch(ctx, lon, lat, size_m, px):
                calls.append(name)
                if isinstance(result, Exception):
                    raise result
                return chip(name, result)

            return fetch

        fakes = {n: sources.Source(n, None, float(k), make(n, r)) for k, (n, r) in enumerate(spec.items())}
        monkeypatch.setattr(sources, "SOURCES", fakes)
        return calls

    return install


def run(mock_ctx, names: str, lon: float = 10.0, lat: float = 50.0) -> Chip:
    async def go():
        ctx = mock_ctx(lambda r: None, imagery_sources=names)
        try:
            return await imagery_chip(lon, lat, size_m=400, px=64, ctx=ctx)
        finally:
            await ctx.aclose()

    return asyncio.run(go())


def test_route_by_country():
    names = ["naip", "sentinel2"]
    assert [s.name for s in sources.route(-71.06, 42.36, names)] == ["naip", "sentinel2"]  # Boston
    assert [s.name for s in sources.route(11.58, 48.14, names)] == ["sentinel2"]  # Munich
    assert [s.name for s in sources.route(-40.0, 40.0, names)] == ["sentinel2"]  # mid-Atlantic: no region
    assert [s.name for s in sources.route(11.58, 48.14, ["naip"])] == []
    assert sources.areas_of(11.58, 48.14) == {"DE-BY", "DE"}


def test_first_full_chip_wins(mock_ctx, fake_sources):
    calls = fake_sources({"sharp": 1.0, "coarse": 1.0})
    c = run(mock_ctx, "sharp,coarse")
    assert c.source == "sharp"
    assert calls == ["sharp"]


def test_no_imagery_or_a_failure_falls_through(mock_ctx, fake_sources):
    calls = fake_sources({"sharp": None, "broken": ToolError("x", "down"), "coarse": 0.95})
    c = run(mock_ctx, "sharp,broken,coarse")
    assert c.source == "coarse"
    assert calls == ["sharp", "broken", "coarse"]


def test_best_partial_chip_when_nothing_is_full(mock_ctx, fake_sources):
    fake_sources({"sharp": 0.5, "coarse": 0.7, "worse": 0.2})
    assert run(mock_ctx, "sharp,coarse,worse").source == "coarse"


def test_nothing_anywhere_explains_every_source(mock_ctx, fake_sources):
    fake_sources({"sharp": None, "coarse": None})
    c = run(mock_ctx, "sharp,coarse")
    assert not c.ok
    assert c.reason == "no sharp here; no coarse here"


def test_all_failed_raises_the_first_error(mock_ctx, fake_sources):
    fake_sources({"a": ToolError("x", "down"), "b": ToolError("s2", "down too")})
    with pytest.raises(ToolError, match="x: down"):
        run(mock_ctx, "a,b")


@pytest.mark.parametrize(
    "err",
    [ToolError("pc", "HTTP 403: You have exceeded a rate limit", 403), ToolError("pc", "busy", 429)],
)
def test_a_rate_limit_is_raised_not_skipped(mock_ctx, fake_sources, err):
    """So the harness backs off and retries NAIP instead of quietly checking a US site on a 10 m image."""
    calls = fake_sources({"sharp": err, "coarse": 1.0})
    with pytest.raises(ToolError):
        run(mock_ctx, "sharp,coarse")
    assert calls == ["sharp"]


def test_fallback_is_logged(mock_ctx, fake_sources, caplog):
    fake_sources({"sharp": None, "coarse": 1.0})
    with caplog.at_level("WARNING"):
        assert run(mock_ctx, "sharp,coarse").source == "coarse"
    assert any(r.getMessage() == "imagery fallback" for r in caplog.records)


def test_no_source_for_the_country_is_a_chip_with_a_reason(mock_ctx):
    c = run(mock_ctx, "naip", lon=11.58, lat=48.14)  # Munich, NAIP only
    assert not c.ok
    assert "none of the configured sources (naip)" in (c.reason or "")


def test_sources_setting(monkeypatch):
    assert ToolSettings(_env_file=None).imagery_sources == "naip,ortho,cbers4a,esri,sentinel2"
    monkeypatch.setenv("EARTHGREP_IMAGERY_SOURCES", "naip")
    assert ToolSettings(_env_file=None).imagery_sources == "naip"
    assert sources.source_names(" naip , sentinel2 ") == ["naip", "sentinel2"]
    with pytest.raises(ToolError, match="unknown imagery sources"):
        sources.source_names("naip,bing")


def test_best_gsd_m(monkeypatch, mock_ctx):
    from earthgrep_tools import imagery

    class Index:
        def lookup(self, bbox):
            return [] if bbox[0] < -115.5 else ["item"]  # no NAIP at the Nevada test site

    async def index(ctx):
        return Index()

    monkeypatch.setattr(imagery, "_direct_index", index)

    async def go(lon, lat, **kw):
        ctx = mock_ctx(lambda r: None, imagery_sources="naip,ortho,sentinel2", **kw)
        try:
            return await sources.best_gsd_m(lon, lat, ctx)
        finally:
            await ctx.aclose()

    assert asyncio.run(go(-71.06, 42.36, imagery_backend="direct")) == 0.6  # Boston: NAIP
    assert asyncio.run(go(-116.0, 37.04, imagery_backend="direct")) == 10.0  # test site: Sentinel-2
    assert asyncio.run(go(-116.0, 37.04, imagery_backend="pc_tiler")) == 0.6  # no index: NAIP assumed
    assert asyncio.run(go(37.0, -1.3)) == 10.0  # Kenya: outside every source but Sentinel-2
