"""Keyframe layers served by the real search code: build them, then compare with the full layers (plan §4.1, step 2a).

    uv run python -m multiyear_ne.kfserve build --tau 0.97          # -> $EG_KF/tau97/l40-<Y>/<build>-kf0.97/
    uv run python -m multiyear_ne.kfserve bench $EG_WORK/<score run> --tau 0.97

**Format.** For each year Y = 2017 ... 2024 the keyframe set stores only the New England cells whose vector moved:
cos(v_Y, v_2025) < tau. They are written as an ordinary index build of year Y (docs/ms2/index-build.md: per region
`.bin` with each cluster's int8 vectors then uint64 ids, `.offsets` [k, 2], `centroids.f32`, `manifest.json`), with
year Y's own clusters and centroids, so earthgrep_search.index.load_build reads it unchanged. 2025 is the full
`l40-2025` build (the keyframe).

**Serving year Y** = the service's plan + scan (earthgrep_search.index.plan, Scanner; scan_fraction 0.004,
min_cells 655,360, top 20,000 cells, the /v1/search defaults) run twice and merged:
  1. over Y's stored cells (the delta build);
  2. over 2025, keeping 2 x top cells and dropping those stored for Y (their Y vector is in step 1).
Site grouping is earthgrep_search.sites.make_sites (k_sites 100, merge_m 120 m).

**Bench.** The 21 queries of multiyear_ne.keyframe (the solar query and 20 land-cover centroids) for every year
2017-2024, regions = the six New England states, each search run twice (the second, warm run is timed). Against the
full year-Y build with the same plan: cell recall@100 / 1,000 / 20,000, site recall (share of the full search's top
50 sites with a keyframe site within 120 m), scan time, cells scanned. Storage: bytes of the New England shards.
Writes $EG_WORK/kfserve-<run_id>.json and .md.
"""

import argparse
import json
import os
import shutil
import time
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM, decode
from earthgrep.runlog import get_logger, run
from earthgrep_search.index import Build, Scanner, load_build, merge_top, plan, resolve_build_dir
from earthgrep_search.sites import make_sites
from multiyear_ne.keyframe import pick_queries
from multiyear_ne.layers import INDEX, NE, WORK, YEARS, Shard, build_dir

log = get_logger("multiyear-ne")
KF = Path(os.environ.get("EG_KF", "/data/kf"))
KEY = YEARS[-1]
ROW = DIM + 8
FRAC, MIN_CELLS, TOP, K_SITES, MERGE_M = 0.004, 655_360, 20_000, 100, 120.0
CHUNK = 1 << 21


def kf_root(tau: float) -> Path:
    return KF / f"tau{round(tau * 100)}"


def write_delta(src: Shard, keep: np.ndarray, out: Path, region: str) -> int:
    """Copy the cells of `src` (file order) where `keep`, cluster by cluster, as `region`.bin/.offsets in `out`."""
    k = len(src.offsets)
    ids, vecs = src.ids(), src.vectors()
    starts = np.concatenate([[0], np.cumsum(src.offsets[:, 1])[:-1]])
    offsets = np.zeros((k, 2), np.uint64)
    off = 0
    with open(out / f"{region}.bin", "wb", buffering=1 << 24) as f:
        for c in range(k):
            n = int(src.offsets[c, 1])
            if n == 0:
                offsets[c] = (off, 0)
                continue
            sel = keep[starts[c] : starts[c] + n]
            m = int(sel.sum())
            offsets[c] = (off, m)
            if m:
                f.write(vecs[starts[c] : starts[c] + n][sel].tobytes())
                f.write(ids[starts[c] : starts[c] + n][sel].astype("<u8").tobytes())
                off += m * ROW
    offsets.astype("<u8").tofile(out / f"{region}.offsets")
    return off


def build(tau: float) -> None:
    key = {r: Shard(KEY, r).sorted() for r in NE}
    key_bid = json.loads((build_dir(KEY) / "manifest.json").read_text())["build_id"]
    for year in YEARS[:-1]:
        t0 = time.time()
        src_dir = build_dir(year)
        meta = json.loads((src_dir / "manifest.json").read_text())
        bid = f"{meta['build_id']}-kf{tau}"
        out = kf_root(tau) / f"l40-{year}" / bid
        out.mkdir(parents=True, exist_ok=True)
        kept, sizes = {}, {}
        for region in NE:
            src = Shard(year, region)
            ids = src.ids()
            kid, kvec = key[region]
            pos = np.searchsorted(kid, ids)
            if not np.array_equal(kid[np.minimum(pos, len(kid) - 1)], ids):
                raise SystemExit(f"{region} {year}: cells differ from {KEY}; run multiyear_ne.check")
            vecs = src.vectors()
            cos = np.empty(len(ids), np.float32)
            for i in range(0, len(ids), CHUNK):
                cos[i : i + CHUNK] = np.einsum(
                    "ij,ij->i", decode(vecs[i : i + CHUNK]), decode(kvec[pos[i : i + CHUNK]])
                )
            del vecs
            keep = cos < tau
            sizes[region] = write_delta(src, keep, out, region)
            kept[region] = float(keep.mean())
        shutil.copyfile(src_dir / "centroids.f32", out / "centroids.f32")
        manifest = {
            "build_id": bid,
            "k": meta["k"],
            "level_m": meta.get("level_m", 40),
            "regions": list(NE),
            "served_regions": list(NE),
            "keyframe": {"tau": tau, "source_build": meta["build_id"], "key_build": key_bid, "kept": kept},
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
        log.info(
            "delta build",
            extra={"year": year, "kept": kept, "bytes": sum(sizes.values()), "s": round(time.time() - t0)},
        )


def ne_regions(b: Build) -> list[int]:
    return b.region_index(list(NE))


def to_ne(b: Build, reg: np.ndarray) -> np.ndarray:
    """Region indices of build b -> indices into NE (the merged results' common region list)."""
    lut = np.array([NE.index(r) if r in NE else -1 for r in b.regions], np.int16)
    return lut[reg]


def search(b: Build, sc: Scanner, q: np.ndarray, top: int) -> tuple[tuple[np.ndarray, ...], dict]:
    p = plan(b, q, ne_regions(b), FRAC, MIN_CELLS)
    t0 = time.perf_counter()
    ((s, ids, reg),), _ = sc.run(p, q[None, :], top)
    return (s, ids, to_ne(b, reg)), {"ms": (time.perf_counter() - t0) * 1e3, "cells": p.cells, "exact": p.exact}


def in_sorted(x: np.ndarray, sorted_ids: np.ndarray) -> np.ndarray:
    """np.isin for a sorted haystack; np.isin re-sorts all ~57 M stored ids on every call."""
    if not len(sorted_ids):
        return np.zeros(len(x), bool)
    pos = np.minimum(np.searchsorted(sorted_ids, x), len(sorted_ids) - 1)
    return sorted_ids[pos] == x


def search_kf(delta: tuple[Build, Scanner], key: tuple[Build, Scanner], stored: np.ndarray, q: np.ndarray) -> tuple:
    (rd, sd), (rk, sk) = search(*delta, q, TOP), search(*key, q, 2 * TOP)
    drop = in_sorted(rk[1], stored)
    merged = merge_top([rd, tuple(x[~drop] for x in rk)], TOP)
    full_depth = int((~drop).sum()) >= TOP or len(rk[0]) < 2 * TOP  # the 2025 list was deep enough after the drop
    stats = {
        "ms": sd["ms"] + sk["ms"],
        "cells": sd["cells"] + sk["cells"],
        "dropped": int(drop.sum()),
        "deep_enough": full_depth,
    }
    return merged, stats


def sites(res: tuple[np.ndarray, ...]) -> list[dict]:
    s, ids, reg = res
    return make_sites(s, ids, [NE[r] for r in reg.tolist()], k_sites=K_SITES, merge_m=MERGE_M)


def site_recall(full: list[dict], kf: list[dict], n: int = 50, within_m: float = 120.0) -> float:
    """Share of the first n full-layer sites with a keyframe site whose best cell is within `within_m`."""
    if not full[:n] or not kf:
        return float("nan")
    a = np.array([(x["lon"], x["lat"]) for x in full[:n]])
    b = np.array([(x["lon"], x["lat"]) for x in kf])
    dy = (a[:, None, 1] - b[None, :, 1]) * 111_320.0
    dx = (a[:, None, 0] - b[None, :, 0]) * 111_320.0 * np.cos(np.radians(a[:, None, 1]))
    return float((np.hypot(dx, dy).min(axis=1) <= within_m).mean())


def cell_recall(a: np.ndarray, b: np.ndarray) -> dict[str, float]:
    return {str(k): len(np.intersect1d(a[:k], b[:k])) / max(1, min(k, len(a))) for k in (100, 1_000, TOP)}


def ne_bytes(path: Path) -> int:
    return sum((path / f"{r}.bin").stat().st_size for r in NE if (path / f"{r}.bin").exists())


def bench(score_run: Path, tau: float) -> None:
    q, names = pick_queries(score_run, 20, 0)
    full = {y: load_build(resolve_build_dir(INDEX, f"l40-{y}"), f"l40-{y}") for y in YEARS}
    delta = {y: load_build(resolve_build_dir(kf_root(tau), f"l40-{y}"), f"l40-{y}") for y in YEARS[:-1]}
    first = Scanner(full[KEY], os.cpu_count() or 1)
    sc = {("full", y): Scanner(b, first.processes, pool=first.pool) for y, b in full.items()}
    sc |= {("delta", y): Scanner(b, first.processes, pool=first.pool) for y, b in delta.items()}
    first.warm_up()
    storage = {
        "full_per_year": {str(y): ne_bytes(b.path) for y, b in full.items()},
        "delta_per_year": {str(y): ne_bytes(b.path) for y, b in delta.items()},
    }
    storage["full_total"] = sum(storage["full_per_year"].values())
    storage["keyframe_total"] = storage["full_per_year"][str(KEY)] + sum(storage["delta_per_year"].values())
    with run() as run_id:
        res: dict = {"run_id": run_id, "tau": tau, "queries": names, "storage": storage, "years": {}}
        for y in YEARS[:-1]:
            stored = np.sort(np.concatenate([Shard(y, r, index=kf_root(tau)).ids() for r in NE]))
            per = {}
            for j, name in enumerate(names):
                for _ in range(2):  # the second run is timed warm
                    f_res, f_st = search(full[y], sc[("full", y)], q[j], TOP)
                    k_res, k_st = search_kf((delta[y], sc[("delta", y)]), (full[KEY], sc[("full", KEY)]), stored, q[j])
                per[name] = {
                    "cell_recall": cell_recall(f_res[1], k_res[1]),
                    "site_recall_50": site_recall(sites(f_res), sites(k_res)),
                    "full": f_st,
                    "keyframe": k_st,
                }
            res["years"][str(y)] = per
            log.info("year benched", extra={"year": y, "stored": len(stored)})
        path = WORK / f"kfserve-{run_id}.json"
        path.write_text(json.dumps(res, indent=1))
        path.with_suffix(".md").write_text(table(res))
        print(path)
    first.close()


def table(res: dict) -> str:
    st = res["storage"]
    lines = [
        f"# Keyframe tau = {res['tau']} served by earthgrep_search, run {res['run_id']}",
        "",
        f"Storage, six New England states, nine years: full {st['full_total'] / 1e9:.1f} GB, keyframe "
        f"{st['keyframe_total'] / 1e9:.1f} GB ({100 * st['keyframe_total'] / st['full_total']:.0f} %).",
        "",
        "| year | delta GB | cell R@100 med (min) | cell R@1k med | site R@50 med (min) | ms full | ms keyframe "
        "| dropped |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for y, per in res["years"].items():
        v = list(per.values())
        r100 = [x["cell_recall"]["100"] for x in v]
        r1k = [x["cell_recall"]["1000"] for x in v]
        s50 = [x["site_recall_50"] for x in v]
        lines.append(
            f"| {y} | {st['delta_per_year'][y] / 1e9:.2f} | {np.median(r100):.2f} ({min(r100):.2f}) | "
            f"{np.median(r1k):.2f} | {np.nanmedian(s50):.2f} ({np.nanmin(s50):.2f}) | "
            f"{np.median([x['full']['ms'] for x in v]):.0f} | {np.median([x['keyframe']['ms'] for x in v]):.0f} | "
            f"{int(np.median([x['keyframe']['dropped'] for x in v])):,} |"
        )
    solar = [res["years"][y]["solar"] for y in res["years"]]
    lines += [
        "",
        "Solar query per year (cell R@100 / R@1k / site R@50): "
        + ", ".join(
            f"{y} {x['cell_recall']['100']:.2f}/{x['cell_recall']['1000']:.2f}/{x['site_recall_50']:.2f}"
            for y, x in zip(res["years"], solar, strict=True)
        ),
        "",
        "Medians over the 21 queries. ms = scan time of the second (warm) run; keyframe = delta scan + 2025 scan.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("step", choices=["build", "bench"])
    p.add_argument("score_run", type=Path, nargs="?")
    p.add_argument("--tau", type=float, default=0.97)
    args = p.parse_args()
    if args.step == "build":
        build(args.tau)
    else:
        if args.score_run is None:
            p.error("bench needs the score run directory (for the queries)")
        bench(args.score_run, args.tau)


if __name__ == "__main__":
    main()
