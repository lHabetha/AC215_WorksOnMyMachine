"""Atlas P6: gallery of NAIP aerial chips for the top TEST sites of ~60 concepts at 10 m and 40 m.

    python -m c10.atlasp6

Concepts: up to N_CONCEPTS object concepts with P2 results at both levels, chosen round-robin across sources and
tiers (A/B/C by the best headline metric). Per concept and level: its best single-vector method (atlasp5.best_single),
exact search on TEST, the top TOP sites (peak cell of each), hit / miss against the TEST objects. False-positive
gallery: for N_FP concepts, the top TOP sites WITHOUT a hit. Chips: NAIP (USDA aerial imagery, 0.3-1 m) from the
Microsoft Planetary Computer STAC API (anonymous; planetary_computer.sign), the most recent item over the site, a
CHIP_M x CHIP_M window around the peak cell, RGB, 256 px. Output atlas/gallery/index.html + chips/*.png.
NAIP: USDA Farm Service Agency, public domain; served by Microsoft Planetary Computer.
"""

import html
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from c10.atlascore import TOPK, Truth, concepts, safe, site_hits
from c10.atlasp5 import best_single, p2_vector, search_test
from c10.common import DATA, log, upload

N_CONCEPTS = 60
N_FP = 10
TOP = 12
CHIP_M = 400
OUT = DATA / "gallery"
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"


def find_item(cat, lat: float, lon: float):
    """The most recent NAIP item over (lat, lon). Serial calls with exponential backoff: the Planetary Computer STAC API
    rate-limits (16 parallel clients were refused on the first run)."""
    from pystac_client.exceptions import APIError

    d = 0.003
    for attempt in range(7):
        try:
            items = list(cat.search(collections=["naip"], bbox=[lon - d, lat - d, lon + d, lat + d], max_items=20).items())
            return max(items, key=lambda i: str(i.datetime or i.properties.get("datetime", ""))) if items else None
        except APIError as e:
            log("stac retry", attempt=attempt, error=str(e)[:120])
            time.sleep(min(120, 5 * 2 ** attempt))
    return None


def read_chip(item, lat: float, lon: float, path: Path) -> str | None:
    """Write a NAIP RGB chip around (lat, lon) from the item's COG; returns the acquisition date, None on failure."""
    import rasterio
    from PIL import Image
    from pyproj import Transformer
    from rasterio.windows import from_bounds

    try:
        with rasterio.open(item.assets["image"].href) as src:
            x, y = Transformer.from_crs(4326, src.crs, always_xy=True).transform(lon, lat)
            h = CHIP_M / 2
            win = from_bounds(x - h, y - h, x + h, y + h, src.transform)
            arr = src.read([1, 2, 3], window=win, boundless=True, fill_value=0)
        Image.fromarray(np.moveaxis(arr, 0, -1).astype(np.uint8)).resize((256, 256)).save(path)
    except Exception as e:  # noqa: BLE001 - one unreadable chip must not end the gallery
        log("chip failed", file=path.name, error=str(e)[:120])
        return None
    return str(item.datetime.date()) if item.datetime else ""


def chips(entries: list[dict]) -> list[str | None]:
    import planetary_computer
    from pystac_client import Client

    cat = Client.open(STAC, modifier=planetary_computer.sign_inplace)
    items = []
    for i, e in enumerate(entries):
        items.append(None if (OUT / e["file"]).exists() else find_item(cat, e["lat"], e["lon"]))
        if i % 200 == 0:
            log("stac", done=i, of=len(entries))
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(lambda ei: "cached" if (OUT / ei[0]["file"]).exists() else
                             (read_chip(ei[1], ei[0]["lat"], ei[0]["lon"], OUT / ei[0]["file"]) if ei[1] else None),
                             zip(entries, items, strict=True)))


def pick_concepts() -> list[dict]:
    from c10.atlasreport import collect

    cs = [c for c in concepts() if c["type"] == "object"]
    res = collect(cs)
    have = [c for c in cs if c["id"] in res and 10 in res[c["id"]] and 40 in res[c["id"]]]
    groups: dict = {}
    for c in have:
        best = max([v.get("p50") or 0 for lv in res[c["id"]].values() for v in lv.values()], default=0)
        tier = "A" if best >= 0.7 else ("B" if best >= 0.4 else "C")
        groups.setdefault((c["source"], tier), []).append(c)
    out = []
    while len(out) < N_CONCEPTS and any(groups.values()):
        for k in sorted(groups):
            if groups[k] and len(out) < N_CONCEPTS:
                out.append(groups[k].pop(0))
    return out


def main() -> None:
    from c10.st import cell_xy, layer

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "chips").mkdir(exist_ok=True)
    chosen = pick_concepts()
    entries = []
    for level in (10, 40):
        Q, meta = [], []
        for c in chosen:
            m = best_single(c, level)
            v = p2_vector(c, level, m) if m else None
            if v is not None:
                Q.append(v)
                meta.append((c, m))
        if not Q:
            continue
        ids, sc, _ = search_test(level, np.asarray(Q), TOPK[level])
        lay = layer(level)
        from pyproj import Transformer

        for j, (c, m) in enumerate(meta):
            truth = Truth(c)
            li, ls = ids[j], sc[j]
            keep = li >= 0
            li, ls = li[keep], ls[keep]
            zone, x, y, ax, ay = cell_xy(lay, li)
            sh = site_hits(c, truth, level, zone, x, y, ax, ay, ls)
            to_wgs = Transformer.from_crs(5070, 4326, always_xy=True)
            fp_rank = 0
            for rank, (cells, hits) in enumerate(sh[:200]):
                peak = cells[np.argmax(ls[cells])]
                lon, lat = to_wgs.transform(ax[peak], ay[peak])
                top = rank < TOP
                fp = not hits and fp_rank < TOP and chosen.index(c) < N_FP
                if not (top or fp):
                    continue
                fp_rank += not hits
                entries.append({"concept": c["id"], "name": c["name"], "level": level, "method": m, "rank": rank + 1,
                                "hit": bool(hits), "score": round(float(ls[peak]), 4), "lat": round(lat, 5),
                                "lon": round(lon, 5), "gallery": "top" if top else "false positives",
                                "file": f"chips/{safe(c['id'])}-l{level}-{rank + 1}.png"})
    dates = chips(entries)
    for e, d in zip(entries, dates, strict=True):
        e["naip_date"] = d
    (OUT / "entries.json").write_text(json.dumps(entries))
    parts = ["<!doctype html><meta charset='utf-8'><title>Atlas gallery</title><style>body{font:13px system-ui;margin:16px;"
             "max-width:1400px}figure{display:inline-block;margin:4px;width:200px;vertical-align:top}img{width:200px;height:200px;"
             "border:4px solid #999}.hit img{border-color:#1a8a3a}.miss img{border-color:#c0392b}figcaption{font-size:11px}"
             "</style><h1>Concept atlas gallery</h1><p>Top TEST sites of the best single-vector query per concept, at 10 m and "
             "40 m; green = an OSM object of the concept, red = none mapped (OSM is incomplete: red is a lower bound). NAIP "
             "imagery: USDA FSA via Microsoft Planetary Computer. Embeddings: AlphaEarth Foundations (Google, Google DeepMind). "
             "Map data (c) OpenStreetMap contributors, ODbL.</p>"]
    for gal in ("top", "false positives"):
        parts.append(f"<h2>{gal}</h2>")
        for c in chosen:
            for level in (10, 40):
                es = [e for e in entries if e["concept"] == c["id"] and e["level"] == level and e["gallery"] == gal]
                if not es:
                    continue
                parts.append(f"<h3>{html.escape(c['name'])} ({c['source']}) - {level} m, {es[0]['method']}</h3>")
                for e in es:
                    cls = "hit" if e["hit"] else "miss"
                    link = f"https://www.google.com/maps/@{e['lat']},{e['lon']},400m/data=!3m1!1e3"
                    img = f"<img src='{e['file']}' alt=''>" if e["naip_date"] else "<div>no NAIP</div>"
                    parts.append(f"<figure class='{cls}'>{img}<figcaption>#{e['rank']} {cls} score {e['score']}<br>"
                                 f"<a href='{link}'>{e['lat']}, {e['lon']}</a> NAIP {e['naip_date'] or '-'}</figcaption></figure>")
    (OUT / "index.html").write_text("\n".join(parts))
    upload(OUT, "gallery")
    log("gallery done", concepts=len(chosen), chips=sum(bool(d) for d in dates), entries=len(entries))


if __name__ == "__main__":
    main()
