"""Storage test for the change store: the share of cells that would keep all nine years at each threshold, measured
on a sample of whole regions and extrapolated to the world.

    python -m earthgrep_search.history share s3://<data bucket> --out DIR [--frac 0.06] [--seed 0]

Rule (Linus's whole-history-or-nothing rule of 31 Oct 2026, Anthony's "history-max" in
experiments/multiyear-ne/src/multiyear_ne/history.py): a cell keeps all nine vectors when the minimum over the older
years of cos(v_Y, v_newest) is below tau (tau = 1 - t; 0.90 is the plan's choice). Anthony measured two places only:
9.2 % of cells at 0.90 in New England, 26.3 % in the Netherlands.

Sample: in every country, regions in a seeded random order until they hold `frac` of the country's cells (at least
one region; regions above `max_cells` are skipped unless the country has no other). Each sampled region is read whole
for every year from <store>/index/l<level>-<year>/<newest build>/, joined by cell id and reduced to histograms: one of
min cos per cell, one per older year of cos(v_Y, v_newest) (the per-year keyframe, for comparison). Bins are 1/1000
wide from 0.5 to 1.0, so every tau on that grid can be read off afterwards. Results per region go to
<out>/regions/<region>.json as they finish (a rerun skips those); the summary to <out>/summary.json and summary.md.

World estimate per tau: in each country, sampled kept cells / sampled cells x the country's cells, summed. The 90 %
interval is a bootstrap over the sampled regions within each country; a country with one sampled region adds no
spread there, so the interval is optimistic (the per-region numbers in the output show the real spread).

Bytes per kept cell: 9 x 64 B vectors + 8 B id = 584 B ("store"); plus 9 x 16 B compressed codes = 728 B ("with
codes", the optional fast first pass of the design). Keyframe: 72 B per (cell, older year) with cos < tau.
"""

import argparse
import json
import os
import time
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM, MASKED, decode
from earthgrep.runlog import get_logger
from earthgrep_search.index import NONE_REGION, ROW_BYTES
from earthgrep_search.remote import Store, newest_builds, open_store

log = get_logger("history")

YEARS = tuple(range(2017, 2026))
LO = 0.5  # histogram floor: everything below lands in bin 0
STEP = 1000  # bins per unit of cos
NBINS = round((1 - LO) * STEP) + 2  # [< 0.5], 500 bins over [0.5, 1.0), [>= 1.0]
TAUS = (0.97, 0.95, 0.93, 0.92, 0.90, 0.88, 0.85, 0.80)
CODE_BYTES = 16  # per year: PCA-32 at 4 bits
BUDGET_TB = 4.5  # free NVMe on the search box after the layers it keeps (Linus, 4 Nov 2026: keep ~200 GB spare)
CHUNK = 1 << 20  # rows decoded at once (two float32 copies of 256 MiB)
PART = 64 << 20  # bytes per ranged GET
ROW_COST = 320  # bytes of RAM per cell of the region being joined (newest year + one older year + indices)


def store_bytes(cells: float, years: int = len(YEARS), codes: bool = False) -> float:
    """Bytes of the change store for `cells` kept cells: every year's int8 vector and one id, optionally codes."""
    return cells * (years * DIM + 8 + (years * CODE_BYTES if codes else 0))


def bins(cos: np.ndarray) -> np.ndarray:
    """Histogram bin of each cos: 0 below LO, i in 1..500 for [LO + (i-1)/STEP, LO + i/STEP), NBINS-1 for >= 1."""
    # + 1e-7: (0.95 - 0.5) * 1000 is 449.99999999999994 in floating point; a cos on a bin edge belongs above it
    i = np.floor((np.asarray(cos, np.float64) - LO) * STEP + 1e-7).astype(np.int64) + 1
    return np.clip(i, 0, NBINS - 1)


def below(hist: np.ndarray, tau: float) -> np.ndarray:
    """Counts with cos < tau, from histograms along the last axis (tau on the 1/STEP grid)."""
    return np.asarray(hist)[..., : round((tau - LO) * STEP) + 1].sum(axis=-1)


def country(region: str) -> str:
    return region.split("-", 1)[0]


def served(region: str) -> bool:
    return region not in (NONE_REGION, "NONE") and not region.endswith("-NONE")


def pick(cells: dict[str, int], frac: float, seed: int, max_cells: int) -> list[str]:
    """The sample: per country (sorted), regions in a seeded random order until they hold frac of its cells."""
    rng = np.random.default_rng(seed)
    groups: dict[str, list[str]] = {}
    for r in sorted(cells):
        if served(r) and cells[r] > 0:
            groups.setdefault(country(r), []).append(r)
    out: list[str] = []
    for c in sorted(groups):
        rs = groups[c]
        total = sum(cells[r] for r in rs)
        order = [rs[i] for i in rng.permutation(len(rs))]
        ok = [r for r in order if cells[r] <= max_cells] or [min(rs, key=lambda r: cells[r])]
        got = 0
        for r in ok:
            out.append(r)
            got += cells[r]
            if got >= frac * total:
                break
    return out


def layer_keys(store: Store, years: tuple[int, ...], level: int) -> tuple[dict[int, str], dict[str, int]]:
    """({year: index/l<level>-<year>/<newest build>}, {region: cells} of the newest year)."""
    builds = newest_builds(store)
    keys = {}
    for y in years:
        name = f"l{level}-{y}"
        if name not in builds:
            raise SystemExit(f"no finished build of {name} under index/")
        keys[y] = f"index/{name}/{builds[name]}"
    manifest = json.loads(store.get(f"{keys[max(years)]}/manifest.json"))
    regions = manifest["regions"]
    if not isinstance(regions, dict):
        raise SystemExit(f"{keys[max(years)]}/manifest.json: regions without cell counts")
    return keys, {r: int(e["cells"]) for r, e in regions.items()}


def region_keys(
    store: Store, years: tuple[int, ...], level: int, roots: list[str]
) -> tuple[dict[str, dict[int, str]], dict[str, int]]:
    """Per region {year: key} when one year's cells come from several builds (the recluster of 26 Nov 2026: a new
    newest year, plus supplement builds of the added countries for the older years). `roots` are prefixes holding
    l<level>-<year>/<build>/ (e.g. "history/recluster/2025-v1/index", "index"); for each year a region is read from
    the first root whose newest build lists it. The regions are those of the newest year's first build."""
    per_root = [newest_builds(store, r) for r in roots]
    listed: dict[str, dict[str, int]] = {}

    def regions_of(key: str) -> dict[str, int]:
        if key not in listed:
            m = json.loads(store.get(f"{key}/manifest.json"))
            if not isinstance(m["regions"], dict):
                raise SystemExit(f"{key}/manifest.json: regions without cell counts")
            listed[key] = {r: int(e["cells"]) for r, e in m["regions"].items()}
        return listed[key]

    def builds(y: int) -> list[str]:
        name = f"l{level}-{y}"
        return [f"{root}/{name}/{b[name]}" for root, b in zip(roots, per_root, strict=True) if name in b]

    newest = builds(max(years))
    if not newest:
        raise SystemExit(f"no finished build of l{level}-{max(years)} under {roots}")
    cells = regions_of(newest[0])
    keys: dict[str, dict[int, str]] = {r: {} for r in cells}
    for y in years:
        for key in builds(y):
            for r in regions_of(key):
                if r in keys and y not in keys[r]:
                    keys[r][y] = key
        missing = sorted(r for r in keys if y not in keys[r])
        if missing:
            raise SystemExit(f"l{level}-{y}: no build under {roots} has {missing[:10]} ({len(missing)} regions)")
    return keys, cells


def read_region(store: Store, key: str, region: str, threads: int) -> tuple[np.ndarray, np.ndarray, int]:
    """(ids uint64 [n], int8 vectors [n, 64], bytes read) of one region in file order; the .bin is read whole in
    parallel ranged GETs (format: earthgrep_search.index)."""
    off = np.frombuffer(store.get(f"{key}/{region}.offsets"), dtype="<u8").reshape(-1, 2).astype(np.int64)
    size = int(off[-1, 0] + off[-1, 1] * ROW_BYTES) if len(off) else 0
    raw = np.empty(size, np.uint8)

    def one(a: int) -> None:
        b = min(a + PART, size)
        data = store.get_range(f"{key}/{region}.bin", a, b)
        if len(data) != b - a:
            raise OSError(f"{key}/{region}.bin: got {len(data)} of {b - a} bytes at {a}")
        raw[a:b] = np.frombuffer(data, np.uint8)

    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(one, range(0, size, PART)))
    blocks = off[off[:, 1] > 0]
    n = int(blocks[:, 1].sum())
    ids = np.empty(n, np.uint64)
    vecs = np.empty((n, DIM), np.int8)
    pos = 0
    for o, c in blocks:
        vecs[pos : pos + c] = raw[o : o + c * DIM].view(np.int8).reshape(c, DIM)
        ids[pos : pos + c] = raw[o + c * DIM : o + c * ROW_BYTES].view("<u8")
        pos += c
    return ids, vecs, size


def region_share(store_url: str, keys: dict[int, str], region: str, threads: int) -> dict:
    """Histograms of one region (see the module docstring). Runs in a worker process."""
    store = open_store(store_url)
    if store is None:
        raise SystemExit(f"cannot open {store_url}")
    t0 = time.time()
    newest = max(keys)
    ids, vecs, nbytes = read_region(store, keys[newest], region, threads)
    order = np.argsort(ids, kind="stable")
    ids, vecs = ids[order], vecs[order]
    del order
    n = len(ids)
    if n > 1 and (ids[1:] == ids[:-1]).any():
        raise ValueError(f"{region} {newest}: duplicate cell ids")
    masked = {str(newest): int((vecs[:, 0] == MASKED).sum())}
    # The newest year decoded once, as float16 (cos error ~1e-4, a tenth of a histogram bin): each older year then
    # decodes only its own vectors.
    key = np.empty((n, DIM), np.float16)
    for i in range(0, n, CHUNK):
        key[i : i + CHUNK] = decode(vecs[i : i + CHUNK])
    del vecs
    mincos = np.ones(n, np.float32)
    seen = np.zeros(n, np.uint8)
    hist_year: dict[str, list[int]] = {}
    not_in_newest: dict[str, int] = {}
    for y in sorted(keys):
        if y == newest:
            continue
        yids, yvecs, b = read_region(store, keys[y], region, threads)
        nbytes += b
        masked[str(y)] = int((yvecs[:, 0] == MASKED).sum())
        pos = np.searchsorted(ids, yids)
        hit = ids[np.minimum(pos, n - 1)] == yids if n else np.zeros(len(yids), bool)
        not_in_newest[str(y)] = int((~hit).sum())
        if not hit.all():
            pos, yvecs = pos[hit], yvecs[hit]
        del yids, hit
        hist = np.zeros(NBINS, np.int64)
        for i in range(0, len(pos), CHUNK):
            p = pos[i : i + CHUNK]
            c = np.einsum("ij,ij->i", decode(yvecs[i : i + CHUNK]), key[p].astype(np.float32))
            hist += np.bincount(bins(c), minlength=NBINS)
            mincos[p] = np.minimum(mincos[p], c)  # ids are unique, so p has no repeats
            seen[p] += 1
        hist_year[str(y)] = hist.tolist()
        del pos, yvecs
    return {
        "region": region,
        "cells": n,
        "hist_min": np.bincount(bins(mincos), minlength=NBINS).tolist(),
        "hist_year": hist_year,
        "missing_some_year": int((seen < len(keys) - 1).sum()),
        "not_in_newest": not_in_newest,
        "masked": masked,
        "bytes": nbytes,
        "seconds": round(time.time() - t0, 1),
    }


def estimate(
    cells: dict[str, int], results: list[dict], taus: tuple[float, ...], boot: int = 500, seed: int = 0
) -> dict:
    """World numbers per tau from the sampled regions (ratio per country, bootstrap interval; module docstring)."""
    world: dict[str, int] = {}
    for r, n in cells.items():
        if served(r):
            world[country(r)] = world.get(country(r), 0) + n
    rows: dict[str, list[tuple[int, np.ndarray, np.ndarray]]] = {}
    for res in results:
        hm = np.asarray(res["hist_min"])
        hy = np.asarray(list(res["hist_year"].values())).reshape(-1, NBINS)
        kept = np.array([below(hm, t) for t in taus], np.float64)
        frames = np.array([below(hy, t).sum() for t in taus], np.float64)
        rows.setdefault(country(res["region"]), []).append((res["cells"], kept, frames))

    def totals(pick_rows: dict[str, list[tuple[int, np.ndarray, np.ndarray]]]) -> tuple[np.ndarray, np.ndarray]:
        n_all = sum(n for rs in pick_rows.values() for n, _, _ in rs)
        pooled_k = sum((k for rs in pick_rows.values() for _, k, _ in rs), np.zeros(len(taus))) / max(n_all, 1)
        pooled_f = sum((f for rs in pick_rows.values() for _, _, f in rs), np.zeros(len(taus))) / max(n_all, 1)
        kept, frames = np.zeros(len(taus)), np.zeros(len(taus))
        for c, n_c in world.items():
            rs = pick_rows.get(c)
            if rs:
                n_s = sum(n for n, _, _ in rs)
                kept += n_c * sum(k for _, k, _ in rs) / n_s
                frames += n_c * sum(f for _, _, f in rs) / n_s
            else:  # a country without a sampled region: the pooled ratio of all samples
                kept += n_c * pooled_k
                frames += n_c * pooled_f
        return kept, frames

    kept, frames = totals(rows)
    rng = np.random.default_rng(seed)
    boots = []
    for _ in range(boot):
        sample = {c: [rs[i] for i in rng.integers(len(rs), size=len(rs))] for c, rs in rows.items()}
        boots.append(totals(sample)[0])
    lo, hi = np.percentile(np.array(boots), [5, 95], axis=0) if boots else (kept, kept)
    n_world = sum(world.values())
    out = []
    for i, t in enumerate(taus):
        out.append(
            {
                "tau": t,
                "share": kept[i] / n_world,
                "share_90": [lo[i] / n_world, hi[i] / n_world],
                "cells": kept[i],
                "store_tb": store_bytes(kept[i]) / 1e12,
                "store_tb_90": [store_bytes(lo[i]) / 1e12, store_bytes(hi[i]) / 1e12],
                "with_codes_tb": store_bytes(kept[i], codes=True) / 1e12,
                "keyframe_tb": frames[i] * (DIM + 8) / 1e12,
            }
        )
    sampled = sum(r["cells"] for r in results)
    return {
        "world_cells": n_world,
        "sampled_cells": sampled,
        "sampled_regions": len(results),
        "countries": len(world),
        "countries_sampled": len(rows),
        "older_years_full_tb": n_world * (len(YEARS) - 1) * (DIM + 8) / 1e12,
        "taus": out,
        "per_country": {
            c: {
                "regions": len(rs),
                "sampled_cells": sum(n for n, _, _ in rs),
                "country_cells": world.get(c, 0),
                "share": {
                    str(t): float(sum(k[i] for _, k, _ in rs) / sum(n for n, _, _ in rs)) for i, t in enumerate(taus)
                },
            }
            for c, rs in sorted(rows.items())
        },
    }


def markdown(summary: dict, results: list[dict]) -> str:
    s = summary
    lines = [
        "# Change store: storage test",
        "",
        f"Sample: {s['sampled_regions']} regions in {s['countries_sampled']} of {s['countries']} countries, "
        f"{s['sampled_cells'] / 1e9:.2f} B of {s['world_cells'] / 1e9:.1f} B cells "
        f"({s['sampled_cells'] / s['world_cells']:.1%}). Older years in full: {s['older_years_full_tb']:.1f} TB.",
        "",
        "| cos below | cells kept (90 % interval) | store TB (90 %) | with codes TB | fits 4.5 TB? "
        "| per-year keyframe TB |",
        "|---|---|---|---|---|---|",
    ]
    for t in s["taus"]:
        fits = "yes" if t["store_tb_90"][1] <= BUDGET_TB else ("maybe" if t["store_tb"] <= BUDGET_TB else "no")
        lines.append(
            f"| {t['tau']:.2f} | {t['share']:.1%} ({t['share_90'][0]:.1%}-{t['share_90'][1]:.1%}) | "
            f"{t['store_tb']:.2f} ({t['store_tb_90'][0]:.2f}-{t['store_tb_90'][1]:.2f}) | {t['with_codes_tb']:.2f} | "
            f"{fits} | {t['keyframe_tb']:.2f} |"
        )
    head = "| region | cells (M) | " + " | ".join(f"{t:.2f}" for t in TAUS) + " |"
    lines += ["", "Per region (share of cells kept):", "", head]
    lines.append("|---|---|" + "---|" * len(TAUS))
    for r in sorted(results, key=lambda r: r["region"]):
        hm = np.asarray(r["hist_min"])
        shares = " | ".join(f"{below(hm, t) / max(r['cells'], 1):.1%}" for t in TAUS)
        lines.append(f"| {r['region']} | {r['cells'] / 1e6:.1f} | {shares} |")
    return "\n".join(lines) + "\n"


def mem_bytes() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def run_share(args: argparse.Namespace) -> dict:
    store = open_store(args.store)
    if store is None:
        raise SystemExit(f"cannot open {args.store}")
    years = tuple(args.years)
    keys, cells = layer_keys(store, years, args.level)
    regions = args.regions or pick(cells, args.frac, args.seed, args.max_cells)
    out = Path(args.out)
    (out / "regions").mkdir(parents=True, exist_ok=True)
    todo = sorted((r for r in regions if not (out / "regions" / f"{r}.json").is_file()), key=lambda r: -cells[r])
    budget = int(mem_bytes() * args.mem_frac)
    log.info(
        "share start",
        extra={
            "regions": len(regions),
            "todo": len(todo),
            "cells": sum(cells[r] for r in regions),
            "gb_to_read": round(sum(cells[r] for r in todo) * len(years) * ROW_BYTES / 1e9, 1),
            "workers": args.workers,
            "mem_budget_gb": round(budget / 1e9, 1),
            "keys": keys,
        },
    )
    t0, done_cells, read = time.time(), 0, 0
    total_cells = sum(cells[r] for r in todo)
    with ProcessPoolExecutor(args.workers) as pool:
        running: dict[Future, tuple[str, int]] = {}
        queue = list(todo)
        while queue or running:
            reserved = sum(need for _, need in running.values())
            while queue and len(running) < args.workers:
                need = cells[queue[0]] * ROW_COST + (1 << 30)
                if running and reserved + need > budget:
                    # the biggest waiting region does not fit next to the running ones: try a smaller one
                    fit = next((r for r in queue if cells[r] * ROW_COST + (1 << 30) + reserved <= budget), None)
                    if fit is None:
                        break
                    queue.remove(fit)
                    r = fit
                else:
                    r = queue.pop(0)
                need = cells[r] * ROW_COST + (1 << 30)
                running[pool.submit(region_share, args.store, keys, r, args.threads)] = (r, need)
                reserved += need
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for f in finished:
                r, _ = running.pop(f)
                res = f.result()
                (out / "regions" / f"{r}.json").write_text(json.dumps(res))
                done_cells += cells[r]
                read += res["bytes"]
                el = time.time() - t0
                log.info(
                    "region done",
                    extra={
                        "region": r,
                        "cells": res["cells"],
                        "kept_090": round(float(below(np.asarray(res["hist_min"]), 0.90)) / max(res["cells"], 1), 4),
                        "seconds": res["seconds"],
                        "progress": f"{done_cells / max(total_cells, 1):.1%}",
                        "gb_read": round(read / 1e9, 1),
                        "mb_per_s": round(read / max(el, 1e-9) / 1e6),
                        "eta_min": round(el / max(done_cells, 1) * (total_cells - done_cells) / 60, 1),
                    },
                )
    results = [json.loads((out / "regions" / f"{r}.json").read_text()) for r in regions]
    summary = estimate(cells, results, TAUS) | {"keys": keys, "seed": args.seed, "frac": args.frac}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    (out / "summary.md").write_text(markdown(summary, results))
    log.info("share done", extra={"minutes": round((time.time() - t0) / 60, 1), "out": str(out)})
    return summary


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("share", help="storage test: share of cells kept per threshold (module docstring)")
    p.add_argument("store", help="s3://<data bucket> or a local directory holding index/")
    p.add_argument("--out", required=True)
    p.add_argument("--frac", type=float, default=0.06, help="share of each country's cells to sample")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument(
        "--max-cells", type=int, default=150_000_000, help="skip bigger regions unless a country has no other"
    )
    p.add_argument("--regions", nargs="+", help="these regions instead of a sample")
    p.add_argument("--years", type=int, nargs="+", default=list(YEARS))
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 1, help="at most; RAM (--mem-frac) limits it too")
    p.add_argument("--threads", type=int, default=16, help="parallel ranged GETs per worker")
    p.add_argument("--mem-frac", type=float, default=0.75, help="share of RAM the running regions may use")
    p.set_defaults(func=run_share)
