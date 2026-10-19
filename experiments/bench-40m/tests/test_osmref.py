from shapely.geometry import Point

from bench40m import osmref


def _square(x0, y0, d):
    return [[x0, y0], [x0 + d, y0], [x0 + d, y0 + d], [x0, y0 + d], [x0, y0]]


def _rec(fid, gtype, coords, **tags):
    return {"type": "Feature", "id": fid, "geometry": {"type": gtype, "coordinates": coords}, "properties": tags}


def test_osmium_ids_map_to_osm_objects():
    assert osmref.osm_id("n42") == "node/42"
    assert osmref.osm_id("w42") == "way/42"
    assert osmref.osm_id("a84") == "way/42"  # areas from closed ways: 2 * way id
    assert osmref.osm_id("a85") == "relation/42"  # areas from multipolygon relations: 2 * relation id + 1


def test_areas_and_nodes_of_the_concept_become_polygons():
    hole = _square(-100.995, 41.005, 0.005)
    records = [
        _rec("a2", "MultiPolygon", [[_square(-100, 40, 0.01)]], aeroway="aerodrome", iata="AAA", name="A"),
        _rec("a5", "MultiPolygon", [[_square(-101, 41, 0.02), hole]], aeroway="aerodrome", iata="BBB"),
        _rec("n3", "Point", [-102.0, 42.0], aeroway="aerodrome", iata="CCC", name="C"),
        _rec("a8", "MultiPolygon", [[_square(-103, 43, 0.01)]], aeroway="aerodrome"),  # no iata: not an airport
        _rec("n9", "Point", [-104.0, 44.0]),  # an untagged member node osmium kept for geometry
    ]
    feats = osmref.to_features(records, osmref.is_airport, node_radius_m=1000)
    by_id = {f["osm"]: f for f in feats}
    assert set(by_id) == {"way/1", "relation/2", "node/3"}
    assert by_id["way/1"]["geometry"].contains(Point(-99.995, 40.005))
    assert by_id["way/1"]["iata"] == "AAA"
    rel = by_id["relation/2"]["geometry"]
    assert rel.contains(Point(-100.99, 41.01))
    assert not rel.contains(Point(-100.9925, 41.0075))  # inside the inner ring: a hole
    node = by_id["node/3"]["geometry"]
    assert node.contains(Point(-102.0, 42.0))
    assert 0.008 < node.bounds[3] - 42.0 < 0.01  # ~1000 m north
    assert by_id["node/3"]["from_node"]
    assert not by_id["way/1"]["from_node"]


def test_open_ways_are_dropped_not_guessed():
    line = _rec("w9", "LineString", _square(-100, 40, 0.01)[:3], power="plant", **{"plant:source": "solar"})
    assert osmref.to_features([line], osmref.is_solar, node_radius_m=100) == []


def test_solar_needs_a_solar_power_plant():
    tags = {"power": "plant", "plant:source": "solar"}
    assert osmref.is_solar(tags)
    assert not osmref.is_solar(tags | {"plant:source": "gas"})
    assert not osmref.is_solar({"power": "generator", "generator:source": "solar"})


def test_conus_keeps_coastal_features_and_drops_those_in_a_neighbour_or_outside_the_box():
    import geopandas as gpd
    from shapely.geometry import box

    neighbour = box(-118, 30, -110, 32.5)  # a stand-in for Mexico
    feats = gpd.GeoDataFrame(
        {"osm": ["coast", "mex", "alaska", "inland"]},
        geometry=[
            box(-118.41, 33.93, -118.40, 33.95),
            box(-117, 32.4, -116.9, 32.45),
            box(-150, 61, -149.9, 61.1),
            box(-100, 40, -99.9, 40.1),
        ],
        crs="EPSG:4326",
    )
    kept = osmref.in_conus(feats, neighbour)
    assert kept["osm"].tolist() == ["coast", "inland"]
