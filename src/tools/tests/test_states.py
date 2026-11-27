import pytest

from earthgrep_tools import country_regions, get_region, region_of, regions
from earthgrep_tools.osm import resolve_area


def test_regions_match_the_index_files():
    rs = regions()
    assert len(rs) == 581  # the 2025 recluster (Nov 2026): 49 countries, Romania and Greece dropped, 8 added
    assert len({r.country for r in rs}) == 49
    assert all(r.searchable for r in rs)
    conus = [r.id for r in rs if r.conus]
    assert len(conus) == 49  # 48 contiguous + DC
    assert "US-DC" in conus
    assert "US-AK" not in conus
    assert "US-HI" not in conus
    ma = get_region("US-MA")
    assert ma.name == "Massachusetts"
    assert ma.country == "US"
    w, s, e, n = ma.bbox
    assert -73.6 < w < -73.4
    assert 41.1 < s < 41.3
    assert -70.0 < e < -69.8
    assert 42.8 < n < 43.0


@pytest.mark.parametrize("q", ["US-MA", "MA", "ma", "Massachusetts", " massachusetts "])
def test_get_region_accepts_ids_codes_and_names(q):
    assert get_region(q).id == "US-MA"


@pytest.mark.parametrize(("q", "want"), [("DE-BY", "DE-BY"), ("de-by", "DE-BY"), ("NL", "NL"), ("UY-MO", "UY-MO")])
def test_get_region_outside_the_us(q, want):
    assert get_region(q).id == want


def test_get_region_unknown():
    with pytest.raises(KeyError, match="unknown region"):
        get_region("Atlantis")


def test_country_regions():
    de = country_regions("Germany")
    assert len(de) == 16
    assert {r.country for r in de} == {"DE"}
    assert country_regions("br") == regions(country="BR")
    assert len(country_regions("BR")) == 27
    assert country_regions("DE") == []  # "DE" is Delaware: get_region answers it
    assert get_region("DE").id == "US-DE"
    assert country_regions("Atlantis") == []


def test_resolve_area_country():
    area, keep, (w, s, e, n) = resolve_area("Germany", None, [])
    assert area == "DE"
    assert keep is not None
    assert len(keep) == 16
    assert 5.5 < w < 6.2
    assert 47.0 < s < 47.5
    assert 14.8 < e < 15.2
    assert 54.8 < n < 55.2
    assert resolve_area("NL", None, [])[0] == "NL"
    assert resolve_area(None, None, [])[0] == "CONUS"
    assert len(resolve_area(None, None, [])[1] or ()) == 49


@pytest.mark.parametrize(
    ("lon", "lat", "want"),
    [
        (-71.0589, 42.3601, "US-MA"),
        (-77.0365, 38.8977, "US-DC"),
        (-97.74, 30.27, "US-TX"),
        (-70.5, 42.3, None),
        (-149.9, 61.2, "US-AK"),
        (11.58, 48.14, "DE-BY"),
        (4.90, 52.37, "NL"),
        (-56.16, -34.90, "UY-MO"),
        (2.35, 48.85, "FR-IDF"),
        (139.69, 35.69, None),
    ],
)
def test_region_of(lon, lat, want):
    assert region_of(lon, lat) == want
