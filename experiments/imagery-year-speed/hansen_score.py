"""Score the label runs against Hansen Global Forest Change v1.13 (loss through 2025).

    uv run python hansen_score.py places.json dev_labels.json out/ [--out hansen.json]

Data: Hansen/UMD/Google/USGS/NASA, Global Forest Change 2000-2025 (v1.13), CC-BY 4.0, 30 m (1 arc-second grid,
0.00025 deg), 10x10 deg tiles named by their top-left corner. Layers used: treecover2000 (percent canopy, 0-100)
and lossyear (0 = no loss, k = loss in 2000 + k). Read by HTTPS range reads (GDAL /vsicurl), no download.

Per place we only have the box (results: the site's box; examples: the bbox of the OSM outline), so:
- results: loss_frac = share of the box's 30 m pixels with lossyear 2021-2025; forest2020_frac = share with
  treecover2000 >= 30 and no loss 2001-2020. Truth "lost" = loss_frac >= LOSS_FRAC (also reported at 0.1 and 0.4).
- examples: truth "forest in 2020" = forest2020_frac >= 0.5 over the bbox (the centre pixel when the box is smaller).
A label counts as yes for sure_yes / likely_yes; anything else (no, unsure, none) counts as no.
"""

import argparse
import json
import math
import os
from pathlib import Path

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "4")

import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from rasterio.windows import Window, from_bounds  # noqa: E402

V = "GFC-2025-v1.13"
BASE = f"/vsicurl/https://storage.googleapis.com/earthenginepartners-hansen/{V}/Hansen_{V}"
YES = {"sure_yes", "likely_yes"}
LOSS_FRAC = 0.2
_open: dict[str, object] = {}


def tile(layer: str, lat_top: int, lon_left: int) -> object:
    name = f"{abs(lat_top):02d}{'N' if lat_top >= 0 else 'S'}_{abs(lon_left):03d}{'E' if lon_left >= 0 else 'W'}"
    key = f"{layer}_{name}"
    if key not in _open:
        _open[key] = rasterio.open(f"{BASE}_{layer}_{name}.tif")
    return _open[key]


def pixels(layer: str, w: float, s: float, e: float, n: float) -> np.ndarray:
    """Every pixel of the layer whose centre falls in the box, across tile edges; at least the centre pixel."""
    out = []
    for top in range(math.ceil(s / 10) * 10, math.ceil(n / 10) * 10 + 10, 10):
        for left in range(math.floor(w / 10) * 10, math.floor(e / 10) * 10 + 10, 10):
            tw, ts, te, tn = max(w, left), max(s, top - 10), min(e, left + 10), min(n, top)
            if tw >= te or ts >= tn:
                continue
            ds = tile(layer, top, left)
            win = from_bounds(tw, ts, te, tn, ds.transform).round_offsets().round_lengths()  # ty: ignore
            if win.width >= 1 and win.height >= 1:
                out.append(ds.read(1, window=win).ravel())  # ty: ignore
    if not out or sum(a.size for a in out) == 0:
        cx, cy = (w + e) / 2, (s + n) / 2
        ds = tile(layer, math.ceil(cy / 10) * 10, math.floor(cx / 10) * 10)
        r, c = ds.index(cx, cy)  # ty: ignore
        out = [ds.read(1, window=Window(c, r, 1, 1)).ravel()]  # ty: ignore
    return np.concatenate(out)


def facts(row: list[float]) -> dict[str, float]:
    _, _, w, s, e, n = row
    loss = pixels("lossyear", w, s, e, n).astype(int)
    tc = pixels("treecover2000", w, s, e, n).astype(int)
    m = min(loss.size, tc.size)  # same grid; guard against an off-by-one at a tile edge
    loss, tc = loss[:m], tc[:m]
    forest2020 = (tc >= 30) & ~((loss >= 1) & (loss <= 20))
    return {
        "px": int(m),
        "loss_frac": round(float(((loss >= 21) & (loss <= 25)).mean()), 3),
        "loss2020_frac": round(float((loss == 20).mean()), 3),
        "forest2020_frac": round(float(forest2020.mean()), 3),
        "treecover2000_mean": round(float(tc.mean()), 1),
    }


def score(labels: list[str | None], truth: list[bool]) -> dict[str, float | int]:
    yes = [lab in YES for lab in labels]
    tp = sum(y and t for y, t in zip(yes, truth))
    fp = sum(y and not t for y, t in zip(yes, truth))
    fn = sum((not y) and t for y, t in zip(yes, truth))
    tn = sum((not y) and (not t) for y, t in zip(yes, truth))
    return {"yes": tp + fp, "tp": tp, "fp": fp, "fn": fn, "tn": tn, "accuracy": round((tp + tn) / len(truth), 3),
            "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall": round(tp / (tp + fn), 3) if tp + fn else None}  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("places")
    ap.add_argument("dev_labels")
    ap.add_argument("runs_dir")
    ap.add_argument("--out", default="hansen.json")
    a = ap.parse_args()
    places = json.load(open(a.places))
    dev = json.load(open(a.dev_labels))
    runs = {p.stem: json.load(open(p)) for p in sorted(Path(a.runs_dir).glob("L*.json"))}
    out: dict[str, object] = {"version": V, "loss_frac_line": LOSS_FRAC, "phases": {}}
    for phase in ("examples", "results"):
        f = [facts(r) for r in places[phase]]
        labels = {k: [i["label"] for i in r["phases"][phase]["items"]] for k, r in runs.items()}
        labels["dev"] = [x[0] if x else None for x in dev[phase]]
        res: dict[str, object] = {"facts": f}
        if phase == "results":
            for line in (0.1, LOSS_FRAC, 0.4):
                truth = [x["loss_frac"] >= line for x in f]
                res[f"line_{line}"] = {"truth_lost": sum(truth), **{k: score(v, truth) for k, v in labels.items()}}
        else:
            truth = [x["forest2020_frac"] >= 0.5 for x in f]
            res["forest"] = {"truth_forest": sum(truth), **{k: score(v, truth) for k, v in labels.items()}}
        out["phases"][phase] = res  # ty: ignore
        print(f"== {phase}")
        for key, block in res.items():
            if key == "facts":
                continue
            print(f"  {key}: truth {[v for k, v in block.items() if k.startswith('truth')][0]} of {len(f)}")  # ty: ignore
            for k, s in block.items():  # ty: ignore
                if not k.startswith("truth"):
                    print(f"    {k:7s} {s}")
    json.dump(out, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
