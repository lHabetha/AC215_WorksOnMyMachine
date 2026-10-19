"""Atlas P1: label sources besides OSM, downloaded on the VM (public, no keys). A source that fails is logged in
DATA/labels/ext-sources.json and skipped; the atlas continues without it.

    python -m c10.atlasext --source cdl|nlcd|uswtdb|eia

- cdl:    USDA NASS Cropland Data Layer 2024, 30 m, EPSG:5070 (nass.usda.gov ... 2024_30m_cdls.zip)
- nlcd:   Annual NLCD Collection 1 v1, land cover 2024, 30 m, EPSG:5070 (mrlc.gov data bundle)
- uswtdb: USGS U.S. Wind Turbine Database (energy.usgs.gov/uswtdb, CSV), turbine points
- eia:    EIA-860M (monthly generator inventory, August 2026, "Operating" sheet): generator technology, capacity,
          operating year and plant coordinates (the annual EIA-860 zips returned HTTP 503 on 17 Oct 2026)
Rasters become DATA/labels/raster-{src}.npy (uint8, full CONUS, memory-mapped) + raster-{src}.json (transform);
their classes become LANDCOVER concepts, sampled at the centres of a 40 m grid of every subset tile (every
SAMPLE_STRIDE-th 40 m cell) and written as DATA/labels/rsamples-{src}.parquet (lat, lon, tile, class). Point sources
become OBJECT concepts (point-dominated) in DATA/labels/objects-{src}.parquet.
"""

import argparse
import json
import subprocess
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from c10.common import DATA, log, upload, write_json

UA = {"User-Agent": "Mozilla/5.0 (earthgrep research; public data download)"}
URLS = {
    "cdl": ["https://www.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2024_30m_cdls.zip"],
    "nlcd": ["https://www.mrlc.gov/downloads/sciweb1/shared/mrlc/data-bundles/Annual_NLCD_LndCov_2024_CU_C1V1.zip"],
    "uswtdb": ["https://energy.usgs.gov/uswtdb/assets/data/uswtdbCSV.zip",
               "https://eerscmap.usgs.gov/uswtdb/assets/data/uswtdbCSV.zip"],
    "eia": ["https://www.eia.gov/electricity/data/eia860m/xls/august_generator2026.xlsx",
            "https://www.eia.gov/electricity/data/eia860m/xls/july_generator2026.xlsx"],
}
SAMPLE_STRIDE = 4  # every 4th 40 m cell in both directions: 512 x 512 samples per tile
D = DATA / "labels"


def download(src: str) -> tuple[Path, str]:
    dst = D / "dl" / (f"{src}.xlsx" if URLS[src][0].endswith(".xlsx") else f"{src}.zip")
    dst.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for url in URLS[src]:
        for attempt in range(3):
            try:
                if dst.exists() and not zipfile.is_zipfile(dst):  # an HTML error page saved earlier
                    dst.unlink()
                if not dst.exists():
                    with requests.get(url, headers=UA, stream=True, timeout=120) as r:
                        r.raise_for_status()
                        tmp = dst.with_suffix(".tmp")
                        with tmp.open("wb") as fh:
                            for part in r.iter_content(1 << 24):
                                fh.write(part)
                        if not zipfile.is_zipfile(tmp):
                            tmp.unlink()
                            raise requests.RequestException(f"{url}: not a zip/xlsx file")
                        tmp.replace(dst)
                return dst, url
            except requests.RequestException as e:
                last = repr(e)
                time.sleep(20 * (attempt + 1))
    raise RuntimeError(f"{src}: every URL failed ({last})")


def raster(src: str) -> dict:
    import rasterio

    z, url = download(src)
    with zipfile.ZipFile(z) as zf:
        tif = next(n for n in zf.namelist() if n.lower().endswith(".tif"))
        zf.extract(tif, D / "dl")
    path = D / "dl" / tif
    with rasterio.open(path) as r:
        arr = np.lib.format.open_memmap(D / f"raster-{src}.npy", mode="w+", dtype=np.uint8, shape=(r.height, r.width))
        for _, win in r.block_windows(1):
            arr[win.row_off : win.row_off + win.height, win.col_off : win.col_off + win.width] = r.read(1, window=win)
        arr.flush()
        meta = {"src": src, "url": url, "file": tif, "crs": r.crs.to_string(), "transform": list(r.transform)[:6],
                "height": r.height, "width": r.width}
    path.unlink()
    write_json(D / f"raster-{src}.json", meta)
    return meta


def sample_raster(src: str, meta: dict) -> pd.DataFrame:
    """Class at the centre of every SAMPLE_STRIDE-th 40 m cell of every subset tile (valid 40 m cells only)."""
    from pyproj import Transformer

    from c10.st import layer

    arr = np.load(D / f"raster-{src}.npy", mmap_mode="r")
    a, b, c, d, e, f = meta["transform"]
    lay = layer(40)
    rows = []
    for t, m in enumerate(lay.tiles):
        rr, cc = np.meshgrid(np.arange(SAMPLE_STRIDE // 2, m.height, SAMPLE_STRIDE),
                             np.arange(SAMPLE_STRIDE // 2, m.width, SAMPLE_STRIDE), indexing="ij")
        offs = (rr * m.width + cc).ravel()
        vec = lay.vectors(t)
        offs = offs[np.asarray(vec[offs, 0]) != -128]
        x, y = m.cell_xy(offs)
        tr = Transformer.from_crs(m.epsg, meta["crs"], always_xy=True)
        ax, ay = tr.transform(x, y)
        col = ((np.asarray(ax) - c) / a).astype(np.int64)
        row = ((np.asarray(ay) - f) / e).astype(np.int64)
        ok = (row >= 0) & (row < meta["height"]) & (col >= 0) & (col < meta["width"])
        cls = np.zeros(len(offs), np.uint8)
        idx = np.flatnonzero(ok)
        order = np.argsort(row[idx])
        cls[idx[order]] = arr[row[idx][order], col[idx][order]]
        lon, lat = Transformer.from_crs(m.epsg, 4326, always_xy=True).transform(x, y)
        rows.append(pd.DataFrame({"tile": t, "off40": offs, "lat": lat, "lon": lon, "cls": cls}))
    return pd.concat(rows, ignore_index=True)


def uswtdb() -> pd.DataFrame:
    z, url = download("uswtdb")
    with zipfile.ZipFile(z) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        df = pd.read_csv(zf.open(name), low_memory=False)
    df = df.rename(columns={"xlong": "lon", "ylat": "lat"})
    df["concept"] = "uswtdb:wind_turbine"
    df["name"] = df.get("p_name", "")
    df["capacity_mw"] = df.get("t_cap", np.nan) / 1000
    df["op_year"] = df.get("p_year", np.nan)
    df.attrs["url"] = url
    return df[["concept", "name", "lat", "lon", "capacity_mw", "op_year"]]


TECH = {  # EIA-860 technology -> concept
    "Solar Photovoltaic": "solar_pv", "Onshore Wind Turbine": "wind", "Natural Gas Fired Combined Cycle": "gas",
    "Natural Gas Fired Combustion Turbine": "gas", "Natural Gas Steam Turbine": "gas",
    "Natural Gas Internal Combustion Engine": "gas", "Conventional Steam Coal": "coal",
    "Conventional Hydroelectric": "hydro", "Nuclear": "nuclear", "Batteries": "battery",
}


def eia() -> pd.DataFrame:
    z, url = download("eia")
    raw = pd.read_excel(z, sheet_name="Operating", header=None)
    hdr = next(i for i in range(30) if "Plant ID" in raw.iloc[i].astype(str).tolist())
    g = raw.iloc[hdr + 1 :].copy()
    g.columns = raw.iloc[hdr].astype(str).tolist()
    g = g[g["Technology"].isin(TECH)]
    g["tech"] = g["Technology"].map(TECH)
    g["Nameplate Capacity (MW)"] = pd.to_numeric(g["Nameplate Capacity (MW)"], errors="coerce")
    g["Operating Year"] = pd.to_numeric(g["Operating Year"], errors="coerce")
    agg = g.groupby(["Plant ID", "tech"]).agg(name=("Plant Name", "first"), lat=("Latitude", "first"),
                                              lon=("Longitude", "first"), capacity_mw=("Nameplate Capacity (MW)", "sum"),
                                              op_year=("Operating Year", "min")).reset_index()
    agg["lat"] = pd.to_numeric(agg["lat"], errors="coerce")
    agg["lon"] = pd.to_numeric(agg["lon"], errors="coerce")
    agg["concept"] = "eia:" + agg["tech"]
    agg.attrs["url"] = url
    return agg[["concept", "name", "lat", "lon", "capacity_mw", "op_year"]]


def point_objects(df: pd.DataFrame, src: str) -> None:
    from earthgrep_index.layerview import split_ids

    from c10.st import layer, locate_many

    tiles = json.loads((D / "splits.json").read_text())["tiles"]
    df = df.dropna(subset=["lat", "lon"])
    ids = locate_many(layer(40), df["lat"].to_numpy(float), df["lon"].to_numpy(float))
    df = df[ids >= 0].copy()
    t = split_ids(ids[ids >= 0])[0]
    df["tile"] = t
    df["split"] = [tiles[i]["split"] for i in t]
    df["side"] = [tiles[i]["side"] for i in t]
    df["from_point"] = True
    df["area_m2"] = 0.0
    df.reset_index(drop=True).to_parquet(D / f"objects-{src}.parquet")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, choices=list(URLS))
    args = p.parse_args()
    D.mkdir(parents=True, exist_ok=True)
    status_f = D / f"ext-{args.source}.json"
    try:
        if args.source in ("cdl", "nlcd"):
            meta = raster(args.source)
            s = sample_raster(args.source, meta)
            s.to_parquet(D / f"rsamples-{args.source}.parquet")
            res = {"ok": True, "url": meta["url"], "samples": len(s), "classes": int(s["cls"].nunique())}
            upload(D / f"rsamples-{args.source}.parquet", f"labels/rsamples-{args.source}.parquet")
            upload(D / f"raster-{args.source}.json", f"labels/raster-{args.source}.json")
            (D / "dl" / f"{args.source}.zip").unlink(missing_ok=True)
        else:
            df = uswtdb() if args.source == "uswtdb" else eia()
            url = df.attrs.get("url")
            point_objects(df, args.source)
            res = {"ok": True, "url": url, "objects": int(len(pd.read_parquet(D / f"objects-{args.source}.parquet")))}
            upload(D / f"objects-{args.source}.parquet", f"labels/objects-{args.source}.parquet")
    except (RuntimeError, KeyError, StopIteration, ValueError, OSError, ImportError, zipfile.BadZipFile,
            subprocess.CalledProcessError) as e:  # a failed source is recorded and skipped (plan: document and continue)
        res = {"ok": False, "error": repr(e)[:500]}
    res["source"] = args.source
    res["date"] = time.strftime("%FT%TZ", time.gmtime())
    write_json(status_f, res)
    upload(status_f, f"labels/{status_f.name}")
    log("done", **res)


if __name__ == "__main__":
    main()
