import geopandas as gpd
import pytest

from earthgrep_labels import osm

# ~0.002 deg is ~200 m: a 4 ha plant, a 1 ha array inside it, a separate 4 ha array, a rooftop, a tiny array, a farm.
SQUARES = {
    1: (-100.000, 30.000, 0.002),  # plant
    2: (-99.9995, 30.0005, 0.001),  # generator array inside the plant -> merged with it
    3: (-99.990, 30.000, 0.002),  # standalone generator array
    4: (-99.980, 30.000, 0.002),  # rooftop generator -> dropped
    5: (-99.970, 30.000, 0.0003),  # tiny array (< 0.5 ha) -> dropped
    6: (-99.960, 30.000, 0.002),  # farmland, not solar
}
TAGS = {
    1: {"power": "plant", "plant:source": "solar", "name": "Sunny", "start_date": "2016-05"},
    2: {"power": "generator", "generator:source": "solar", "generator:method": "photovoltaic"},
    3: {"power": "generator", "generator:source": "solar", "start_date": "2024"},
    4: {"power": "generator", "generator:source": "solar", "location": "roof"},
    5: {"power": "generator", "generator:source": "solar"},
    6: {"landuse": "farmland"},
}


def _osm_xml(path):
    nodes, ways, nid = [], [], 1
    for wid, (lon, lat, d) in SQUARES.items():
        ids = []
        for x, y in [(lon, lat), (lon + d, lat), (lon + d, lat + d), (lon, lat + d)]:
            nodes.append(f'<node id="{nid}" version="1" lat="{y}" lon="{x}"/>')
            ids.append(nid)
            nid += 1
        nds = "".join(f'<nd ref="{i}"/>' for i in [*ids, ids[0]])
        tags = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in TAGS[wid].items())
        ways.append(f'<way id="{wid}" version="1">{nds}{tags}</way>')
    path.write_text('<?xml version="1.0"?><osm version="0.6">' + "".join(nodes + ways) + "</osm>")
    return path


def test_extract_keeps_ground_mounted_solar(tmp_path):
    areas = osm.extract(_osm_xml(tmp_path / "t.osm"))
    assert sorted(areas.osm_id) == ["w1", "w2", "w3", "w5"]  # rooftop and farmland dropped
    sites = osm.to_sites(areas, "TX")
    assert len(sites) == 2  # plant+inner array merged; tiny array dropped
    plant = sites.loc[sites.n_parts == 2].iloc[0]
    assert plant["name"] == "Sunny"
    assert plant["year"] == 2016
    assert set(sites.year.dropna()) == {2016, 2024}
    assert (sites.area_ha >= osm.MIN_AREA_HA).all()


@pytest.mark.parametrize(
    ("tags", "kind"),
    [
        ({"power": "plant", "generator:source": "solar"}, "plant"),
        ({"power": "plant", "plant:source": "wind"}, None),
        ({"power": "generator", "generator:source": "solar", "building": "yes"}, None),
        ({"power": "generator", "generator:source": "solar", "generator:place": "roof"}, None),
    ],
)
def test_is_solar_area(tags, kind):
    assert osm.is_solar_area(tags) == kind


def test_load_reports_missing_states(tmp_path):
    with pytest.raises(FileNotFoundError, match="earthgrep_labels osm"):
        osm.load(tmp_path, ["TX"])
    out = tmp_path / "osm" / "solar"
    out.mkdir(parents=True)
    osm.to_sites(gpd.GeoDataFrame(columns=["osm_id", "geometry"], geometry="geometry", crs=4326), "TX").to_parquet(
        out / "TX.parquet"
    )
    assert len(osm.load(tmp_path, ["TX"])) == 0
