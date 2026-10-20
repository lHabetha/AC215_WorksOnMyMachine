import pytest

from earthgrep_agents.backends import ChipUnavailable, EarthgrepTools, ToolError
from earthgrep_tools import Chip, OsmFindResult, Place
from earthgrep_tools import ToolError as ToolsError


class StubTools:
    """Stands in for the earthgrep_tools module: real result models, no network."""

    ToolError = ToolsError

    async def osm_find(self, tags, region=None, bbox=None, limit=50):
        ring = [[-71.1, 42.3], [-71.0, 42.3], [-71.0, 42.4], [-71.1, 42.3]]
        places = [
            Place(
                osm_id="way/1",
                osm_type="way",
                name="A",
                tags={},
                lon=-71.05,
                lat=42.35,
                kind="polygon",
                geometry={"type": "Polygon", "coordinates": [ring]},
            ),
            Place(osm_id="node/2", osm_type="node", name=None, tags={}, lon=-71.2, lat=42.2, kind="point"),
        ]
        return OsmFindResult(
            places=places, total=2, sampled=False, complete=True, filters=tags, area="US-MA", endpoint=None
        )

    async def imagery_chip(self, lon, lat, size_m=400, px=512):
        if lon > 0:
            return Chip(chip_id="c0", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, reason="at sea")
        return Chip(
            chip_id="c1", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, png_bytes=b"png", coverage=1.0
        )

    async def geocode(self, text, country="us"):
        raise ToolsError("nominatim", "Nominatim is busy, try again in a minute", 503)


@pytest.fixture
def tools():
    t = EarthgrepTools()
    t.t = StubTools()  # ty: ignore[invalid-assignment]
    return t


async def test_osm_result_becomes_dicts_with_summary(tools):
    res = await tools.osm_find(["leisure=golf_course"], "US-MA", None, 20)
    assert [p["kind"] for p in res["places"]] == ["polygon", "point"]
    assert res["total"] == 2
    assert res["summary"]


async def test_chip_without_imagery_raises_with_reason(tools):
    assert (await tools.imagery_chip(-71.0, 42.3, 400, 512))["png_bytes"] == b"png"
    with pytest.raises(ChipUnavailable, match="at sea"):
        await tools.imagery_chip(10.0, 42.3, 400, 512)


async def test_tool_errors_keep_their_message_for_the_model(tools):
    with pytest.raises(ToolError, match="Nominatim is busy"):
        await tools.geocode("Boston")
