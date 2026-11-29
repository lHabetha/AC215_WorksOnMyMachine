"""Decode the 2023 and 2025 JP2 zips onto one common 15 cm grid (EPSG:6348, 1,500 m tiles), RGBN, uncompressed tiled
GeoTIFF on the NVMe so that any parcel window reads in milliseconds. 2025's 7.5 cm quarter tiles are area-averaged."""
import os, re, sys, time, zipfile, glob, collections
os.environ.update(GDAL_NUM_THREADS="2", GDAL_CACHEMAX="256")
import numpy as np, rasterio
from rasterio.enums import Resampling
from rasterio.windows import from_bounds
from concurrent.futures import ProcessPoolExecutor, as_completed
RAW, OUT = "/nvme/raw", "/nvme/pair"
X, Y = {"C": 300000, "D": 400000}, {"F": 4500000, "G": 4600000}
N = 10000
def key(p):
    m = re.search(r"(19T([CD])([FG])(\d{3})(\d{3}))(?:_(\w\w))?\.zip$", p)
    return m[1], X[m[2]] + int(m[4]) * 100, Y[m[3]] + int(m[5]) * 100
def vsi(z):
    with zipfile.ZipFile(z) as f:
        return f"/vsizip/{z}/" + next(n for n in f.namelist() if n.lower().endswith(".jp2"))
def job(year, name, x, y, zips):
    out = f"{OUT}/{name}_{year}.tif"
    if os.path.exists(out): return name, year, "have", 0
    t = time.time(); a = np.zeros((4, N, N), np.uint8); info = []
    for z in zips:
        with rasterio.open(vsi(z)) as d:
            b = d.bounds; info.append((d.crs.to_epsg(), round(d.res[0], 4)))
            assert d.crs.to_epsg() == 6348, (z, d.crs)
            l, bt, r, tp = max(b.left, x), max(b.bottom, y), min(b.right, x + 1500), min(b.top, y + 1500)
            c0, c1 = round((l - x) / .15), round((r - x) / .15); r0, r1 = round((y + 1500 - tp) / .15), round((y + 1500 - bt) / .15)
            a[:, r0:r1, c0:c1] = d.read([1, 2, 3, 4], window=from_bounds(l, bt, r, tp, d.transform), out_shape=(4, r1 - r0, c1 - c0), resampling=Resampling.average)
    tmp = out + ".tmp.tif"
    with rasterio.open(tmp, "w", driver="GTiff", width=N, height=N, count=4, dtype="uint8", crs="EPSG:6348", tiled=True, blockxsize=512, blockysize=512,
                       interleave="pixel", transform=rasterio.transform.from_origin(x, y + 1500, .15, .15), photometric="RGB") as o:
        o.write(a)
    os.rename(tmp, out)
    return name, year, info[0], round(time.time() - t, 1)
if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True); jobs = []
    for s, yr in (("coq2023_15cm_jp2", 2023), ("coq2025_jp2", 2025)):
        g = collections.defaultdict(list)
        for z in glob.glob(f"{RAW}/{s}/*.zip"): g[key(z)[0]].append(z)
        for n, zs in g.items(): _, x, y = key(zs[0]); jobs.append((yr, n, min(key(z)[1] for z in zs), min(key(z)[2] for z in zs), zs))
    if len(sys.argv) > 1: jobs = [j for j in jobs if j[1] in sys.argv[1:]]
    print(len(jobs), "jobs", flush=True); t0 = time.time(); bad = 0
    with ProcessPoolExecutor(int(os.environ.get("W", 30))) as ex:
        fs = [ex.submit(job, *j) for j in jobs]
        for i, f in enumerate(as_completed(fs)):
            try:
                r = f.result()
                if i % 50 == 0 or len(jobs) < 10: print(i, r, round(time.time() - t0), flush=True)
            except Exception as e: bad += 1; print("BAD", repr(e)[:300], flush=True)
    print("done bad=", bad, round(time.time() - t0), flush=True)
