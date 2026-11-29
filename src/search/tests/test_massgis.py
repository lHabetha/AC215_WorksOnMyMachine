"""MassGIS photos on the NVMe (earthgrep_search.massgis, POST /v1/massgis/chip): zips of JP2 tiles read in place,
a chip across two tiles, 404 where there is no photo, and the index file kept between starts."""

import base64
import time
import zipfile

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from pyproj import Transformer
from rasterio.transform import from_origin

from earthgrep_search.app import app
from earthgrep_search.massgis import MassgisPhotos

TILE = 1500.0
X0, Y0 = 622_500.0, 4_657_500.0  # top-left of 18TXM225560 (EPSG:6347), as MassGIS's 2025 tile


def jp2_zip(d, name, left, top, value):
    """A MassGIS-like zip: one 4-band JP2 tile (1,500 m at 7.5 m here, to keep the test small)."""
    d.mkdir(parents=True, exist_ok=True)
    res, n = 7.5, int(TILE / 7.5)
    data = np.full((4, n, n), value, dtype=np.uint8)
    jp2 = d / f"{name}.jp2"
    with rasterio.open(jp2, "w", driver="JP2OpenJPEG", width=n, height=n, count=4, dtype="uint8", crs="EPSG:6347",
                       transform=from_origin(left, top, res, res)) as ds:  # fmt: skip
        ds.write(data)
    with zipfile.ZipFile(d / f"{name}.zip", "w") as z:
        z.write(jp2, f"{name}.jp2")
        z.writestr(f"{name}.jp2.xml", "<metadata/>")
    jp2.unlink()


@pytest.fixture
def photos(tmp_path):
    root = tmp_path / "massgis" / "raw"
    jp2_zip(root / "coq2025_jp2", "oq25_18TXM225560", X0, Y0, 100)
    jp2_zip(root / "coq2025_jp2", "oq25_18TXM240560", X0 + TILE, Y0, 200)  # the tile to the east
    (root / "coq2025_jp2" / "COQ2025INDEX_POLY.zip").write_bytes(b"not an image")
    jp2_zip(root / "coq2023_15cm_jp2", "18TXM225560", X0, Y0, 50)
    return root


def lonlat(x: float, y: float) -> tuple[float, float]:
    lon, lat = Transformer.from_crs("EPSG:6347", "EPSG:4326", always_xy=True).transform(x, y)
    return float(lon), float(lat)


def test_chip_reads_tiles_in_their_zips(photos):
    m = MassgisPhotos(photos)
    m.refresh()
    assert m.years() == [2025, 2023]
    assert m.status["coq2025_jp2"] == "ready (2 tiles)"  # the index zip is skipped
    assert m.status["coq2019_15cm_jp2"] == "missing"
    lon, lat = lonlat(X0 + 750, Y0 - 750)
    c = m.chip(lon, lat, 2025, 120, 64)
    assert c is not None
    assert c["jpeg"][:3] == b"\xff\xd8\xff"
    assert (c["year"], c["crs"], c["tiles"]) == (2025, "EPSG:6347", ["oq25_18TXM225560.zip"])
    assert c["native_m_per_px"] == 7.5
    assert m.chip(lon, lat, 2023, 120, 64)["set"] == "coq2023_15cm_jp2"
    assert m.chip(lon, lat, 2019, 120, 64) is None  # not on disk
    far_lon, far_lat = lonlat(X0 - 5000, Y0)
    assert m.chip(far_lon, far_lat, 2025, 120, 64) is None  # no tile there

    e_lon, e_lat = lonlat(X0 + TILE - 10, Y0 - 750)
    edge = m.chip(e_lon, e_lat, 2025, 400, 64)  # across the two 2025 tiles
    assert sorted(edge["tiles"]) == ["oq25_18TXM225560.zip", "oq25_18TXM240560.zip"]
    with rasterio.MemoryFile(edge["jpeg"]) as mem, mem.open() as ds:
        a = ds.read(1)
    assert a[:, :20].mean() < 130 < a[:, -20:].mean()  # west half from the first tile, east half from the second

    again = MassgisPhotos(photos)  # the index file is reused while the set's zips stay the same
    again.refresh()
    assert again.years() == [2025, 2023]
    assert (photos.parent / "index" / "coq2025_jp2.json").exists()
    jp2_zip(photos / "coq2023_15cm_jp2", "18TXM240560", X0 + TILE, Y0, 60)  # the copy brings another zip
    again.refresh()
    assert again.status["coq2023_15cm_jp2"] == "ready (2 tiles)"


def test_unwritable_index_dir_still_serves(photos, tmp_path, monkeypatch):
    """28 Nov 2026 on the box: the index directory was root-owned, every round failed and scanned all zips again."""
    import earthgrep_search.massgis as mg

    blocker = tmp_path / "not-a-dir"  # mkdir under a file fails even as root (chmod would not stop root)
    blocker.write_text("x")
    calls = []
    real = mg._scan_zip
    monkeypatch.setattr(mg, "_scan_zip", lambda z: calls.append(z.name) or real(z))
    m = MassgisPhotos(photos, index_dir=blocker / "index")
    m.refresh()
    assert m.status["coq2025_jp2"] == "ready (2 tiles)"
    assert m.years() == [2025, 2023]
    lon, lat = lonlat(X0 + 750, Y0 - 750)
    assert m.chip(lon, lat, 2025, 120, 64) is not None
    n = len(calls)
    m.refresh()  # kept in memory: nothing scanned again
    assert len(calls) == n == 4  # 3 zips of 2025 (one is the index zip) + 1 of 2023


def test_chip_endpoint(photos, tmp_path, monkeypatch):
    for k, v in {
        "EARTHGREP_INDEX_DIR": tmp_path / "index",
        "EARTHGREP_CACHE_DIR": tmp_path / "cache",
        "EARTHGREP_ALLOW_NO_TOKEN": 1,
        "EARTHGREP_MASSGIS_DIR": photos,
    }.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.delenv("SEARCH_INTERNAL_TOKEN", raising=False)
    with TestClient(app) as client:
        for _ in range(100):  # the sets are indexed in a background thread
            if client.get("/v1/massgis").json()["years"] == [2025, 2023]:
                break
            time.sleep(0.05)
        lon, lat = lonlat(X0 + 750, Y0 - 750)
        r = client.post("/v1/massgis/chip", json={"lon": lon, "lat": lat, "year": 2025, "size_m": 120, "px": 64})
        assert r.status_code == 200, r.text
        j = r.json()
        assert base64.b64decode(j["jpeg_b64"])[:3] == b"\xff\xd8\xff"
        assert (j["set"], j["year"]) == ("coq2025_jp2", 2025)
        r = client.post("/v1/massgis/chip", json={"lon": lon, "lat": lat, "year": 2019})
        assert r.status_code == 404
        assert client.get("/health").json()["massgis"]["coq2025_jp2"] == "ready (2 tiles)"
