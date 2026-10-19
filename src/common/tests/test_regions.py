import geopandas as gpd
from shapely.geometry import box

from earthgrep import regions


def _fake_index() -> gpd.GeoDataFrame:
    rows = [
        ("gs://alphaearth_foundations/v1/annual/2024/10N/a.tiff", "10N", 2024, box(0, 0, 1, 1)),
        ("gs://alphaearth_foundations/v1/annual/2024/11N/b.tiff", "11N", 2024, box(5, 5, 6, 6)),
        ("gs://alphaearth_foundations/v1/annual/2023/10N/c.tiff", "10N", 2023, box(0, 0, 1, 1)),
    ]
    p, z, y, g = zip(*rows, strict=True)
    return gpd.GeoDataFrame({"path": p, "utm_zone": z, "year": y}, geometry=list(g), crs=4326)


def test_tiles_in_shape_filters_by_shape_and_year(monkeypatch, tmp_path):
    monkeypatch.setattr(regions, "load_index", lambda cache_dir, source: _fake_index())
    refs = regions.tiles_in_shape(tmp_path, 2024, box(0.5, 0.5, 2, 2), source="gcs")
    assert [(r.zone, r.tile_id) for r in refs] == [("10N", "a")]
    assert refs[0].url == "https://storage.googleapis.com/alphaearth_foundations/v1/annual/2024/10N/a.tiff"
