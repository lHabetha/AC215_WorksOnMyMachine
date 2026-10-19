"""Study E6: what are the false positives? OSM context of the top-50 sites without a hit, per class, at 10 m and 40 m.

    python -m c10.studye6

Query: the class's mean-of-5-seeds vector, exact search over the whole subset (E1 seeds excluded as in E1). A false
positive = a top-50 site with no object of the class. Its context = the OSM context features (landuse, natural,
leisure, amenity, man_made, power, aeroway, major roads, non-generic building values; study-osm context.parquet)
intersecting the site's bounding box; each FP site counts every distinct key=value once. "nothing mapped" = no
context feature at all. Output DATA/results/e6.csv (class, level, tag, share of FP sites) and e6-examples.json.
"""

import csv
import json
from collections import Counter

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Transformer

from c10.common import DATA, log, upload, write_json
from c10.st import Truth, evaluate, layer

LEVELS = (10, 40)


def main() -> None:
    truth = Truth()
    groups = json.loads((DATA / "seeds" / "groups.json").read_text())["groups"]
    queries = json.loads((DATA / "seeds" / "queries.json").read_text())["queries"]
    ctx = gpd.read_parquet(DATA / "osm" / "context.parquet").to_crs("EPSG:5070")
    tree = shapely.STRtree(ctx.geometry.to_numpy())
    tags = ctx["tags"].to_numpy()
    to_wgs = Transformer.from_crs(5070, 4326, always_xy=True)
    rows, examples = [], {}
    for lv in LEVELS:
        lay = layer(lv)
        z = np.load(DATA / "exact" / f"l{lv}.npz")
        ids_all, sc_all = z["ids"], z["scores"]
        for qi, q in enumerate(queries):
            if q["kind"] != "mean5":
                continue
            cls = q["cls"]
            ids, sc = ids_all[qi], sc_all[qi]
            keep = ids >= 0
            rows_c = np.flatnonzero(truth.objs["cls"].to_numpy() == cls)
            m = evaluate(truth, cls, lay, ids[keep], sc[keep], lv, groups[cls]["radius_m"], set(q["exclude"]), rows_c)
            fps = [s for s in m["_top_sites"] if not s["hit"]]
            counts, empty = Counter(), 0
            ex = []
            for s in fps:
                hit = tree.query(shapely.box(*s["bbox"]), predicate="intersects")
                kv = set()
                for i in hit:
                    kv |= {f"{k}={v}" for k, v in json.loads(tags[i]).items()}
                counts.update(kv)
                empty += not kv
                if len(ex) < 3:
                    cx, cy = (s["bbox"][0] + s["bbox"][2]) / 2, (s["bbox"][1] + s["bbox"][3]) / 2
                    lon, lat = to_wgs.transform(cx, cy)
                    ex.append({"lat": round(lat, 5), "lon": round(lon, 5), "tags": sorted(kv)[:8],
                               "gmaps": f"https://www.google.com/maps/@{lat:.5f},{lon:.5f},400m/data=!3m1!1e3"})
            n = len(fps)
            rows.append({"cls": cls, "level": lv, "tag": "(false positives among top 50)", "share": n})
            rows.append({"cls": cls, "level": lv, "tag": "(nothing mapped)", "share": round(empty / n, 3) if n else None})
            for t, c in counts.most_common(8):
                rows.append({"cls": cls, "level": lv, "tag": t, "share": round(c / n, 3)})
            examples[f"{cls}|{lv}"] = ex
            log("e6", cls=cls, level=lv, fps=n, empty=empty)
    out = DATA / "results"
    with (out / "e6.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["cls", "level", "tag", "share"])
        w.writeheader()
        w.writerows(rows)
    write_json(out / "e6-examples.json", examples)
    for f in ("e6.csv", "e6-examples.json"):
        upload(out / f, f"results/{f}")


if __name__ == "__main__":
    main()
