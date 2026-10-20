import pytest

from earthgrep_tools import get_region, region_of, regions


def test_regions_match_the_index_shards():
    assert len(regions()) == 56  # Census 2024: 50 states, DC, PR and 4 territories
    ids = [r.id for r in regions(searchable_only=True)]
    assert len(ids) == 49  # 48 contiguous + DC, as in the cluster index
    assert "US-DC" in ids
    assert "US-AK" not in ids
    assert "US-HI" not in ids
    ma = get_region("US-MA")
    assert ma.name == "Massachusetts"
    w, s, e, n = ma.bbox
    assert -73.6 < w < -73.4
    assert 41.1 < s < 41.3
    assert -70.0 < e < -69.8
    assert 42.8 < n < 43.0


@pytest.mark.parametrize("q", ["US-MA", "MA", "ma", "Massachusetts", " massachusetts "])
def test_get_region_accepts_ids_codes_and_names(q):
    assert get_region(q).id == "US-MA"


def test_get_region_unknown():
    with pytest.raises(KeyError, match="unknown region"):
        get_region("Atlantis")


@pytest.mark.parametrize(
    ("lon", "lat", "want"),
    [
        (-71.0589, 42.3601, "US-MA"),
        (-77.0365, 38.8977, "US-DC"),
        (-97.74, 30.27, "US-TX"),
        (-70.5, 42.3, None),
        (-149.9, 61.2, "US-AK"),
        (2.35, 48.85, None),
    ],
)
def test_region_of(lon, lat, want):
    assert region_of(lon, lat) == want
