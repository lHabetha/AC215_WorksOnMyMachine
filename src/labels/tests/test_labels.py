import io
import json
import zipfile

import geopandas as gpd
import pytest

from earthgrep_labels import uspvdb
from earthgrep_labels.__main__ import main

FEATURE = {
    "type": "Feature",
    "properties": {
        "case_id": 1, "p_name": "Test PV", "p_state": "TX", "p_county": "X", "p_year": 2019,
        "p_cap_ac": 5.0, "p_area": 100_000, "p_sys_type": "ground", "p_img_date": 20230101, "p_extra": 1,
    },
    "geometry": {"type": "Polygon", "coordinates": [[[-100, 30], [-99.99, 30], [-99.99, 30.01], [-100, 30]]]},
}  # fmt: skip


def _zip(tmp_path, version=uspvdb.VERSION):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"uspvdb_{version}.geojson", json.dumps({"type": "FeatureCollection", "features": [FEATURE]}))
    p = tmp_path / "uspvdb" / "uspvdbGeoJSON.zip"
    p.parent.mkdir(parents=True)
    p.write_bytes(buf.getvalue())
    return p


def test_load_normalises_columns(tmp_path):
    g = uspvdb.load(_zip(tmp_path))
    assert set(g.columns) == {*uspvdb.COLUMNS.values(), "geometry", "area_ha"} - {"area_m2"}
    assert g.loc[0, "year"] == 2019
    assert g.loc[0, "area_ha"] == 10.0
    assert g.crs.to_epsg() == 4326


def test_load_refuses_other_version(tmp_path):
    with pytest.raises(ValueError, match="expected USPVDB"):
        uspvdb.load(_zip(tmp_path, version="v5_0_20270101"))


def test_cli_builds_parquet_from_cached_zip(tmp_path, monkeypatch):
    monkeypatch.setenv("EARTHGREP_DATA_DIR", str(tmp_path))
    _zip(tmp_path / "cache")
    assert main(["registry", "--name", "uspvdb"]) == 0
    g = gpd.read_parquet(tmp_path / "labels" / "uspvdb" / f"{uspvdb.VERSION}.parquet")
    assert g.loc[0, "state"] == "TX"
    with pytest.raises(NotImplementedError):
        main(["registry", "--name", "faa"])
