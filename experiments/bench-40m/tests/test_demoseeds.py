import geopandas as gpd
from shapely.geometry import box

from bench40m import demoseeds

REGIONS = {"r1": (-101.0, 39.0, -99.0, 41.0), "r2": (-91.0, 39.0, -89.0, 41.0)}


def _ref():
    return gpd.GeoDataFrame(
        [
            {
                "osm": "way/1",
                "name": "big",
                "iata": "BIG",
                "from_node": False,
                "geometry": box(-100.5, 40.0, -100.3, 40.2),
            },
            {
                "osm": "way/2",
                "name": "mid",
                "iata": "MID",
                "from_node": False,
                "geometry": box(-100.0, 40.0, -99.9, 40.1),
            },
            {
                "osm": "way/3",
                "name": "small",
                "iata": "SMA",
                "from_node": False,
                "geometry": box(-99.5, 40.0, -99.48, 40.02),
            },
            {
                "osm": "node/4",
                "name": "pt",
                "iata": "PT",
                "from_node": True,
                "geometry": box(-99.2, 40.0, -99.19, 40.01),
            },
            {
                "osm": "way/5",
                "name": "other",
                "iata": "OTH",
                "from_node": False,
                "geometry": box(-90.5, 40.0, -90.4, 40.1),
            },
        ],
        geometry="geometry",
        crs="EPSG:4326",
    )


def test_confirmed_seeds_first_then_largest_polygons_in_the_region_skipping_masked_cells():
    confirmed = [{"seed_id": "v2-a", "lat": 40.05, "lon": -99.95, "source": "v2"}]  # inside way/2: way/2 not reused
    masked = {(round(40.1, 5), round(-100.4, 5))}  # pretend the cell under way/1's point is masked

    def valid(lat, lon):
        return (round(lat, 5), round(lon, 5)) not in masked

    seeds = demoseeds.pick("airport", "r1", REGIONS["r1"], confirmed, _ref(), n=3, is_valid=valid, round_to=5)
    ids = [s["seed_id"] for s in seeds]
    assert ids[0] == "v2-a"
    assert [s.get("osm") for s in seeds[1:]] == ["way/3"]  # way/1 masked, way/2 holds v2-a, node/4 is a node
    assert all(REGIONS["r1"][0] <= s["lon"] <= REGIONS["r1"][2] for s in seeds)


def test_queries_are_one_mean_query_per_concept_and_region():
    seeds = [
        {"seed_id": "a-r1-0", "concept": "airport", "region": "r1"},
        {"seed_id": "a-r1-1", "concept": "airport", "region": "r1"},
        {"seed_id": "s-r2-0", "concept": "solar_farm", "region": "r2"},
    ]
    q = demoseeds.make_queries(seeds)
    assert [x["query_id"] for x in q] == ["airport-r1", "solar_farm-r2"]
    assert q[0]["seed_ids"] == ["a-r1-0", "a-r1-1"]
    assert q[0]["kind"] == "mean"
