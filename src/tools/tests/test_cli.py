from datetime import date

import pytest

from earthgrep_tools import __main__ as cli
from earthgrep_tools.models import Chip, GeocodeResult, OsmFindResult, Place


def _place(i, kind="polygon"):
    return Place(
        osm_id=f"way/{i}",
        osm_type="way",
        name=f"Club {i}",
        tags={"leisure": "golf_course"},
        lon=-71.0 - i / 10,
        lat=42.0,
        kind=kind,
        area_m2=5e5 if kind == "polygon" else None,
        region="US-MA",
    )


@pytest.fixture
def fakes(monkeypatch):
    calls = {}

    async def osm_find(tags, region=None, bbox=None, limit=50, ctx=None):
        calls["osm"] = (tags, region, bbox, limit)
        return OsmFindResult(
            places=[_place(i) for i in range(12)],
            total=40,
            sampled=True,
            complete=True,
            filters=['["leisure"="golf_course"]'],
            area=region or "bbox",
            endpoint="x",
        )

    async def imagery_chip(lon, lat, size_m=400, px=512, ctx=None):
        calls.setdefault("chips", []).append(size_m)
        return Chip(
            chip_id="c",
            lon=lon,
            lat=lat,
            size_m=size_m,
            px=px,
            gsd_m=size_m / px,
            png_bytes=b"\x89PNG",
            captured=date(2023, 7, 7),
            native_gsd_m=0.3,
            coverage=1.0,
        )

    async def geocode(text, country="us", ctx=None):
        calls["geocode"] = text
        return GeocodeResult(
            name="Worcester",
            display_name="Worcester, MA",
            lon=-71.8,
            lat=42.26,
            bbox=(-71.9, 42.2, -71.7, 42.3),
            region_id="US-MA",
            osm_id=None,
            category="place/city",
        )

    monkeypatch.setattr(cli, "osm_find", osm_find)
    monkeypatch.setattr(cli, "imagery_chip", imagery_chip)
    monkeypatch.setattr(cli, "geocode", geocode)
    return calls


def test_concept_tags():
    assert cli.concept_tags("Golf Courses") == ["leisure=golf_course"]
    assert cli.concept_tags("solar farms") == ["power=plant,plant:source=solar"]
    assert cli.concept_tags("unicorns") is None


def test_demo_state(fakes, tmp_path, capsys):
    assert cli.main(["demo", "golf courses in Massachusetts", "--out", str(tmp_path)]) == 0
    assert fakes["osm"] == (["leisure=golf_course"], "US-MA", None, 20)
    assert len(fakes["chips"]) == 3
    assert all(200 <= s <= 2000 for s in fakes["chips"])
    assert len(list(tmp_path.glob("*.png"))) == 3
    out = capsys.readouterr().out
    assert out.count("way/") >= 10
    assert "Found 40 OSM places" in out


def test_demo_city_uses_geocoder_bbox(fakes, tmp_path):
    assert cli.main(["demo", "stadiums near Worcester, MA", "--out", str(tmp_path)]) == 0
    assert fakes["geocode"] == "Worcester, MA"
    assert fakes["osm"][1] is None
    assert fakes["osm"][2] == [-71.9, 42.2, -71.7, 42.3]


def test_demo_unknown_concept(fakes, capsys):
    assert cli.main(["demo", "unicorns in Massachusetts"]) == 2
    assert "--tags" in capsys.readouterr().err


def test_chip_and_geocode_commands(fakes, tmp_path, capsys):
    assert cli.main(["chip", "-71.06", "42.36", "--out", str(tmp_path / "c.png")]) == 0
    assert (tmp_path / "c.png").read_bytes() == b"\x89PNG"
    assert cli.main(["geocode", "Worcester"]) == 0
    assert '"region_id": "US-MA"' in capsys.readouterr().out
