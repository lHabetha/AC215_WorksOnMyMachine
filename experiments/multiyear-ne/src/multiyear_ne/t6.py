"""Why does T6 "farmland lost to development since 2022" fail (plan §6.8)? Four checks on the same truth and seeds:

    uv run python -m multiyear_ne.t6 $EG_WORK/<score run_id>     # the solar score run, for its query vector

1. **What the positives are:** how many T6 (and T5) positive cells lie on a solar farm (USPVDB v4 or OSM outline,
   buffered by one cell), which NLCD developed class they reach, and how many have no positive neighbour (an isolated
   40 m cell is hard to find at any resolution).
2. **Other methods** (A = 2022, B = 2025; dev, farm = the developed and farmland seeds of multiyear_ne.change):
   both_q2025     dev delta + farm drop with 2025 queries for both years (the best of multiyear_ne.change)
   both_yearq     the same with year-matched queries: q_c(Y) built from the seeds' vectors in year Y, so a year's
                  general offset cancels
   farm_drop      farm(2022) - farm(2025) only
   solar_gain     solar(2025) - solar(2022), q from the solar score run
   dev_or_solar   max(dev delta, solar delta) + farm drop (year-matched)
   both_soft      both_yearq where farm(2022) >= the 1st percentile of the farmland seeds' cell scores, else -9
   generic_farm   1 - cos(v_2022, v_2025), soft farmland gate as above
   both_rel       both_yearq where the cell looks more like farmland than like forest or developed in 2022
                  (relative gate; forest q from the forest seeds of multiyear_ne.forest)
   Metrics as multiyear_ne.change against four truths: strict (T6 as defined), no_solar (solar positives set to
   don't-care), cluster (positives without a positive neighbour set to don't-care), open (farmland = 71, 81 or 82
   in 2021 and 2022: NLCD often calls hay fields grassland), any (developed from y = 2023 or 2024 on, from any class
   but 21: "became developed since 2022").
3. **Samples for NAIP** (2021 before, 2023 after): 20 random positives and, for the best method, 10 true and 20 false
   positives among its top 1,000 cells.
Writes $EG_WORK/t6-<run_id>.json (results) and t6-samples-<run_id>.json (input of multiyear_ne.gallery).
"""

import argparse
import json
from pathlib import Path

import geopandas as gpd
import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger, run
from multiyear_ne import change, nlcd
from multiyear_ne.keyframe import ranked
from multiyear_ne.layers import NE, WORK, Shard
from multiyear_ne.sample_pairs import centre_lonlat
from multiyear_ne.truth import STATES_NE, footprints

log = get_logger("multiyear-ne")
A, B = 2022, 2025
NEG = ("stable_farm", "stable")
STEPS = np.array([d for dr in (-1, 0, 1) for dc in (-1, 0, 1) if (dr, dc) != (0, 0) for d in [(dr << 24) + dc]])


def solar_cells() -> np.ndarray:
    """Sorted ids of every 40 m cell on a New England solar farm (USPVDB v4 or OSM), buffered by one cell."""
    got = [np.concatenate(footprints(src, STATES_NE)["cells_buf"].tolist()) for src in ("uspvdb", "osm")]
    return np.unique(np.concatenate(got).astype(np.uint64))


def isolated(ids: np.ndarray) -> np.ndarray:
    """True where none of a cell's 8 neighbours is in `ids` (same zone; ids sorted)."""
    i64 = ids.astype(np.int64)
    has = np.zeros(len(ids), bool)
    for d in STEPS:
        has |= np.isin(i64 + d, i64, assume_unique=False)
    return ~has


def year_queries(draw: int) -> tuple[dict, dict]:
    """q[(concept, year)] for developed and farmland in A and B, and the farmland soft line (p1 of seed cells) in A."""
    q, line = {}, {}
    for c in ("developed", "farmland", "forest"):
        seeds = gpd.read_parquet(change.seed_file(c, draw))
        for y in (A, B) if c != "forest" else (A,):
            sv = [v for v in change.seed_vectors(seeds, y) if len(v)]
            m = np.mean([v.mean(axis=0) / np.linalg.norm(v.mean(axis=0)) for v in sv], axis=0)
            q[(c, y)] = (m / np.linalg.norm(m)).astype(np.float32)
            if c == "farmland" and y == A:
                line[c] = float(np.percentile(np.concatenate([v @ q[(c, y)] for v in sv]), 1))
    return q, line


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("score_run", type=Path)
    p.add_argument("--draw", type=int, default=0)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    rng = np.random.default_rng(args.seed)
    with run() as run_id:
        q, line = year_queries(args.draw)
        q_solar = np.asarray(json.loads((args.score_run / "seeds.json").read_text())["q"], np.float32)
        names = [("developed", A), ("developed", B), ("farmland", A), ("farmland", B)]
        qa = np.stack([q[k] for k in names] + [q_solar, q[("forest", A)]])  # dev22 dev25 farm22 farm25 solar forest22
        solar = solar_cells()
        parts: dict[str, list] = {
            k: [] for k in ("ids", "sa", "sb", "cos", "lab", "cls", "y", "t5", "reg", "open", "any")
        }
        for region in NE:
            ids, va = Shard(A, region).sorted()
            idb, vb = Shard(B, region).sorted()
            d = np.load(nlcd.OUT / f"{region}.npz")
            if not (np.array_equal(ids, idb) and np.array_equal(ids, d["ids"])):
                raise SystemExit(f"{region}: ids differ between {A}, {B} and the NLCD truth")
            n = len(ids)
            sa, sb, cos = np.empty((n, 6), np.float32), np.empty((n, 6), np.float32), np.empty(n, np.float32)
            for i in range(0, n, change.CHUNK):
                da, db = decode(va[i : i + change.CHUNK]), decode(vb[i : i + change.CHUNK])
                sa[i : i + change.CHUNK], sb[i : i + change.CHUNK] = da @ qa.T, db @ qa.T
                cos[i : i + change.CHUNK] = np.einsum("ij,ij->i", da, db)
            del va, vb
            t = nlcd.tasks(d["cls"])
            lab = np.zeros(n, np.int8)
            lab[t["t6_stable"]] = 3
            lab[t["t6_stable_farm"]] = 2
            lab[t["t6_new"]] = 1
            new, y = nlcd.became_developed(d["cls"], A, B)
            i21, i22 = nlcd.YEARS.index(2021), nlcd.YEARS.index(2022)
            open_farm = np.isin(d["cls"][:, i21], (71, *nlcd.FARM)) & np.isin(d["cls"][:, i22], (71, *nlcd.FARM))
            parts["open"].append(np.where(new & open_farm, 1, np.where(lab == 1, 0, lab)).astype(np.int8))
            parts["any"].append(np.where(new & (d["cls"][:, i22] != nlcd.OPEN_SPACE), 1, np.where(lab == 1, 0, lab)))
            for k, v in (("ids", ids), ("sa", sa), ("sb", sb), ("cos", cos), ("lab", lab)):
                parts[k].append(v)
            parts["cls"].append(d["cls"][:, -1])
            parts["y"].append(y.astype(np.int16))
            parts["t5"].append(t["t5_new"])
            parts["reg"].append(np.full(n, NE.index(region), np.int8))
            log.info("region", extra={"region": region, "cells": n, "t6_new": int((lab == 1).sum())})
        ids, sa, sb, cos, lab = (np.concatenate(parts[k]) for k in ("ids", "sa", "sb", "cos", "lab"))
        cls25, ydev, t5 = np.concatenate(parts["cls"]), np.concatenate(parts["y"]), np.concatenate(parts["t5"])
        reg = np.concatenate(parts["reg"])
        lab_open, lab_any = np.concatenate(parts["open"]).astype(np.int8), np.concatenate(parts["any"]).astype(np.int8)
        on_solar = np.isin(ids, solar)

        # 1. what the positives are
        pos = lab == 1
        iso = np.zeros(len(ids), bool)
        iso[pos] = isolated(ids[pos])
        profile = {
            "t6_positives": int(pos.sum()),
            "t6_on_solar": int((pos & on_solar).sum()),
            "t6_isolated": int(iso.sum()),
            "t6_class_2025": {str(c): int((pos & (cls25 == c)).sum()) for c in nlcd.DEVELOPED},
            "t6_year": {str(yy): int((pos & (ydev == yy)).sum()) for yy in (2023, 2024)},
            "t5_positives": int(t5.sum()),
            "t5_on_solar": int((t5 & on_solar).sum()),
        }
        log.info("t6 profile", extra=profile)

        # 2. methods
        dev_d = sb[:, 1] - sa[:, 0]
        farm_d = sa[:, 2] - sb[:, 3]
        solar_d = sb[:, 4] - sa[:, 4]
        soft = sa[:, 2] >= line["farmland"]
        variants = {
            "both_q2025": (sb[:, 1] - sa[:, 1]) + (sa[:, 3] - sb[:, 3]),
            "both_yearq": dev_d + farm_d,
            "farm_drop": farm_d,
            "solar_gain": solar_d,
            "dev_or_solar": np.maximum(dev_d, solar_d) + farm_d,
            "both_soft": np.where(soft, dev_d + farm_d, change.OFF),
            "generic_farm": np.where(soft, 1 - cos, change.OFF),
            "both_rel": np.where((sa[:, 2] > sa[:, 5]) & (sa[:, 2] > sa[:, 0]), dev_d + farm_d, change.OFF),
        }
        truths = {
            "strict": lab,
            "no_solar": np.where(pos & on_solar, 0, lab).astype(np.int8),  # solar positives -> don't-care
            "cluster": np.where(iso, 0, lab).astype(np.int8),  # isolated positives -> don't-care
            "open": lab_open,
            "any": lab_any,
        }
        profile |= {f"positives_{k}": int((v == 1).sum()) for k, v in truths.items()}
        res: dict = {"run_id": run_id, "a": A, "b": B, "profile": profile, "soft_line": line, "methods": {}}
        for name, score in variants.items():
            score = score.astype(np.float32)
            res["methods"][name] = {k: change.metrics(score, v, NEG, rng) for k, v in truths.items()}
            log.info(
                "t6 method",
                extra={"method": name, **{k: v["precision"]["1000"] for k, v in res["methods"][name].items()}},
            )
        best = max(res["methods"], key=lambda k: res["methods"][k]["strict"]["precision"]["1000"])
        res["best"] = best

        # 3. samples for NAIP
        top = ranked(variants[best].astype(np.float32), 1_000)
        groups = [
            ("Random T6 positives", rng.choice(np.flatnonzero(pos), 20, replace=False)),
            (f"{best}: true positives in its top 1,000", top[lab[top] == 1][:10]),
            (f"{best}: false positives in its top 1,000", rng.permutation(top[lab[top] != 1])[:20]),
        ]
        kind = {0: "don't-care", 1: "positive", 2: "stable farm", 3: "stable developed"}
        bands = []
        for label, idx in groups:
            cells = []
            for i in idx:
                lon, lat = centre_lonlat(int(ids[i]))
                cells.append(
                    {
                        "id": int(ids[i]),
                        "state": NE[reg[i]],
                        "cos": float(cos[i]),
                        "lonlat": (lon, lat),
                        "tag": f"{kind[int(lab[i])]}, NLCD 2025: {int(cls25[i])}"
                        + (", on solar" if on_solar[i] else "")
                        + f", cos {cos[i]:.3f}",
                    }
                )
            bands.append({"label": label, "note": f"{len(cells)} cells", "lo": 0, "hi": 0, "share": 0, "cells": cells})
        samples = {
            "run_id": run_id,
            "a": 2021,
            "b": 2023,
            "cells": len(ids),
            "bands": bands,
            "page_title": "Farmland to Development",
            "title": "Farmland lost to development since 2022: what the truth and the search show",
            "lede": "New England 40 m cells (yellow square) on NAIP 2021 (left, before) and 2023 (right; NAIP has "
            "nothing later, so cells first developed in 2024 still look unbuilt). Labels: Annual NLCD truth for T6, "
            "the cell's NLCD class in 2025 (22-24 developed, 81 pasture/hay, 82 crops), whether it lies on a known "
            f"solar farm, and the cosine between its 2022 and 2025 vectors. Best method: {best}.",
        }
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / f"t6-samples-{run_id}.json").write_text(json.dumps(samples, indent=1))
        path = WORK / f"t6-{run_id}.json"
        path.write_text(json.dumps(res, indent=1))
        print(path)


if __name__ == "__main__":
    main()
