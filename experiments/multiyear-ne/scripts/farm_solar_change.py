"""Farmland converted to solar (New England): /v1/change "gained solar" with and without a "was farmland in
2020" condition, against new USPVDB facilities labelled by their NLCD cover in year A.

Needs /v1/change, which is on branch feat/change-search (src/search), not in this branch's src/: run from this
directory with PYTHONPATH=<a checkout of that branch>/src/search, on the research VM (layers in /data/index):
    YEAR_A=2018 YEAR_B=2023 PYTHONPATH=~/wom-change/src/search uv run python scripts/farm_solar_change.py
Writes $EG_WORK/farm-solar-<A>-<B>.json (results/farm-solar-*.json)."""

import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

A, B = int(os.environ.get("YEAR_A", 2020)), int(os.environ.get("YEAR_B", 2025))
FARM = (81, 82, 71)  # pasture/hay, crops, grassland (NLCD often calls hay fields grassland)
FOREST = (41, 42, 43)
NE = ["US-ME", "US-NH", "US-VT", "US-MA", "US-RI", "US-CT"]


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def main() -> None:
    from earthgrep.aef import decode
    from multiyear_ne.gonogo import NEW, OTHER, STABLE, Truth, line
    from multiyear_ne.layers import Shard
    from multiyear_ne.truth import footprints

    meta = json.loads(Path("/data/work/multiyear-ne/20261027T201014Z-33f1cd1e/seeds.json").read_text())
    lf, lt = line(meta, A, 10), line(meta, B, 10)
    # farmland vector in 2020 from the NLCD-checked OSM farmland seeds (NY/NJ/PA), year-matched
    seeds = pd.read_parquet("/data/work/multiyear-ne/nlcd/seeds-farmland-draw0.parquet")
    means, cell_vecs = [], []
    for region, g in seeds.groupby("region"):
        sh = Shard(A, region)
        for cells in g["cells"]:
            _, v = sh.gather(np.asarray(cells, np.uint64))
            if len(v):
                d = decode(v)
                means.append(unit(d.mean(axis=0)))
                cell_vecs.append(d)
    farm_q = unit(np.mean(means, axis=0)).astype(np.float32)
    farm_scores = np.concatenate(cell_vecs) @ farm_q
    farm_lines = {p: float(np.percentile(farm_scores, p)) for p in (1, 10, 25)}
    print(f"solar lines {A} {lf:.3f} {B} {lt:.3f}; farmland seeds {len(means)}, lines {farm_lines}", flush=True)
    # also: how do the solar seeds score as farmland? (the solar q and farm q should differ)
    print("cos(solar q, farm q) =", float(unit(np.asarray(meta["q"], np.float32)) @ farm_q), flush=True)

    # truth: new facilities (A < year < B) by NLCD 2020 cover of their footprint cells
    g = footprints("uspvdb")
    cls = {}
    for r in NE:
        z = np.load(f"/data/work/multiyear-ne/nlcd/{r}.npz")
        cls[r] = (z["ids"], z["cls"][:, A - 2017])
    cover = []
    for state, cells in zip(g["state"], g["cells"], strict=True):
        ids, c = cls[f"US-{state}"]
        cells = np.asarray(cells, np.uint64)
        pos = np.minimum(np.searchsorted(ids, cells), len(ids) - 1)
        c20 = c[pos[ids[pos] == cells]]
        if not len(c20):
            cover.append("unknown")
        elif np.isin(c20, FARM).mean() >= 0.5:
            cover.append("farm")
        elif np.isin(c20, FOREST).mean() >= 0.5:
            cover.append("forest")
        else:
            cover.append("other")
    g["cover"] = cover
    new = (g["year"] > A) & (g["year"] < B)
    print("new facilities by 2020 cover:", g.loc[new, "cover"].value_counts().to_dict(), flush=True)

    truth = Truth()
    os.environ.update(
        EARTHGREP_INDEX_DIR="/data/index",
        EARTHGREP_LAYER=f"l40-{B}",
        EARTHGREP_CACHE_DIR="/data/work/change-cache",
        SEARCH_INTERNAL_TOKEN="t",
        EARTHGREP_WORKERS="8",
    )
    from fastapi.testclient import TestClient

    from earthgrep_search.app import app

    truth_counts = g.loc[new, "cover"].value_counts().to_dict()
    res = {"lines": {"solar": [lf, lt], "farm": farm_lines}, "truth": truth_counts, "runs": {}}
    with TestClient(app) as c:
        while not c.get("/health").json()["loaded"]:
            time.sleep(1)
        variants = {"no condition": []} | {
            f"was farmland (p{p})": [{"vector": farm_q.tolist(), "layer": "from", "min": m}]
            for p, m in farm_lines.items()
        }
        for name, conds in variants.items():
            body = {
                "vector": meta["q"],
                "layer_from": f"l40-{A}",
                "layer_to": f"l40-{B}",
                "line_from": lf,
                "line_to": lt,
                "regions": NE,
                "k_sites": 100,
                "conditions": conds,
            }
            for _ in range(2):  # second run warm
                r = c.post("/v1/change", json=body, headers={"X-Internal-Token": "t"})
            r.raise_for_status()
            out = r.json()
            peaks = np.array([np.uint64(s["site_id"].split(":")[1]) for s in out["sites"]], np.uint64)
            lab, fac = truth.label(peaks, A, B)
            kinds = []
            for lb, f in zip(lab.tolist(), fac.tolist(), strict=True):
                names = {NEW: f"new solar on {g['cover'].iloc[f]}", STABLE: "older solar", OTHER: "no USPVDB site"}
                kinds.append(names.get(lb, "don't-care"))
            k50 = pd.Series(kinds[:50]).value_counts().to_dict()
            k100 = pd.Series(kinds).value_counts().to_dict()
            pairs = zip(lab.tolist(), fac.tolist(), strict=True)
            farm_fac = len({f for lb, f in pairs if lb == NEW and g["cover"].iloc[f] == "farm"})
            st = out["stats"]
            keys = ("lon", "lat", "change", "score_from", "score_to", "conditions")
            res["runs"][name] = {
                "top50": k50,
                "top100": k100,
                "farm_facilities_top100": farm_fac,
                "stats": {k: st[k] for k in ("candidates", "below_line", "kept", "scan_ms", "join_ms", "ms")},
                "sites": [{k: s[k] for k in keys} | {"kind": kd} for s, kd in zip(out["sites"], kinds, strict=True)],
            }
            print(f"\n{name}: kept {st['kept']:,} of {st['below_line']:,}; {st['ms']:.0f} ms", flush=True)
            print("  top 50 ", k50, flush=True)
            print("  top 100", k100, f"; distinct new farms-on-farmland {farm_fac}", flush=True)
    Path(f"/data/work/multiyear-ne/farm-solar-{A}-{B}.json").write_text(json.dumps(res, indent=1, default=float))


if __name__ == "__main__":
    main()
