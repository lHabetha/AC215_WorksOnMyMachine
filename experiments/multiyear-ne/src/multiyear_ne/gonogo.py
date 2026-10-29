"""Go / no-go of plan §6.5: site-level search for "solar farms built between A and B", method (c) vs baseline (b).

    uv run python -m multiyear_ne.gonogo $EG_WORK/<score run> [<score run> ...]     # one run per seed draw

Per score run (multiyear_ne.score: q from held-out NY/NJ/PA seeds, s_Y = q · v_Y for every New England cell) and
window (T2a 2017→2025, T2b 2018→2023, T2c Maine 2020→2025), following plan §4 and §6.3:

- **Line:** a cell "is solar in year Y" when s_Y >= the p-th percentile of the seeds' own cell scores in Y.
- **(b) static:** cells solar in B → 8-connected sites on each UTM zone's grid → ranked by peak s_B.
- **(c) change:** cells solar in B, not solar in A, and s_B - s_A >= margin → sites → ranked by peak s_B - s_A.
  Swept over p and margin.
- **(d) top-N:** (b)'s top 1,000 sites re-ranked by their peak s_B - s_A (year A read only for those sites; what a
  service would do after a normal year-B search).

A site is labelled by its peak cell against USPVDB footprints buffered by one cell (D18) with the D11 year rule:
new (A < y < B), stable (y < A); sites whose peak lies only on don't-care footprints (y = A, y = B, y > B) are dropped;
sites on no footprint are "other" (false positives or unlisted sites). Metrics over the remaining ranked list:
stable share of the top 50, new sites among the top 10 / 50 / 100, distinct new facilities found in the top 100.

**Go** (plan §6.5) when (c) at least halves (b)'s stable share in the top 50 while finding at least 70 % as many new
facilities in its top 100 as (b) does. Checked on T2b, per draw, for every (p, margin) and for the default (p10,
margin 0). Writes $EG_WORK/gonogo-<run_id>.json and .md.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from earthgrep.runlog import get_logger, run
from multiyear_ne.layers import NE, WORK, YEARS
from multiyear_ne.sample_pairs import centre_lonlat
from multiyear_ne.truth import footprints

log = get_logger("multiyear-ne")

WINDOWS = {"T2a": (2017, 2025, None), "T2b": (2018, 2023, None), "T2c": (2020, 2025, "ME")}
PCTS = (5, 10, 25)
MARGINS = (0.0, 0.02, 0.05, 0.1)
DEFAULT = (10, 0.0)
TOP_N = 1_000
NEIGHBOURS = [(dr, dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if (dr, dc) != (0, 0)]
NEW, STABLE, OTHER, DROP = 1, 2, 3, 0


def sites(ids: np.ndarray, rank: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """8-connected components of the cells `ids` (sorted, packed 40 m ids): (peak cell id, peak rank score) per site,
    best first. Neighbours are the same header with row ± 1, col ± 1, so sites never cross a UTM zone."""
    if not len(ids):
        return ids, rank
    src, dst = [np.arange(len(ids))], [np.arange(len(ids))]
    signed = ids.astype(np.int64)  # headers stay below 2^63 for 40 m northern-hemisphere cells
    for dr, dc in NEIGHBOURS:
        nb = signed + (dr << 24) + dc
        pos = np.minimum(np.searchsorted(signed, nb), len(ids) - 1)
        hit = signed[pos] == nb
        src.append(np.flatnonzero(hit))
        dst.append(pos[hit])
    s, d = np.concatenate(src), np.concatenate(dst)
    _, lab = connected_components(coo_matrix((np.ones(len(s), bool), (s, d)), shape=(len(ids), len(ids))))
    order = np.lexsort((-rank, lab))  # per component, best cell first
    first = np.ones(len(order), bool)
    first[1:] = lab[order][1:] != lab[order][:-1]
    peak = order[first]
    best = np.argsort(-rank[peak], kind="stable")
    return ids[peak[best]], rank[peak[best]]


class Truth:
    """USPVDB footprints buffered by one cell, as a sorted (cell id, facility) table."""

    def __init__(self, state: str | None = None) -> None:
        g = footprints("uspvdb")
        if state:
            g = g[g["state"] == state].reset_index(drop=True)
        self.year = g["year"].to_numpy()
        cells = [np.asarray(c, np.uint64) for c in g["cells_buf"]]
        fac = np.concatenate([np.full(len(c), i) for i, c in enumerate(cells)])
        allc = np.concatenate(cells)
        order = np.argsort(allc, kind="stable")
        self.cells, self.fac = allc[order], fac[order]

    def label(self, peaks: np.ndarray, a: int, b: int) -> tuple[np.ndarray, np.ndarray]:
        """(label per site, facility of a new site or -1)."""
        lo = np.searchsorted(self.cells, peaks, "left")
        hi = np.searchsorted(self.cells, peaks, "right")
        lab = np.full(len(peaks), OTHER, np.int8)
        fac = np.full(len(peaks), -1)
        for i, (x, y) in enumerate(zip(lo, hi, strict=True)):
            if x == y:
                continue
            f = self.fac[x:y]
            yr = self.year[f]
            new = (yr > a) & (yr < b)
            if new.any():
                lab[i], fac[i] = NEW, f[new][0]
            elif (yr < a).any():
                lab[i] = STABLE
            else:
                lab[i] = DROP
        return lab, fac

    def new_count(self, a: int, b: int) -> int:
        return int(((self.year > a) & (self.year < b)).sum())


def metrics(lab: np.ndarray, fac: np.ndarray) -> dict:
    keep = lab != DROP
    lab, fac = lab[keep], fac[keep]
    top = {k: lab[:k] for k in (10, 50, 100)}
    return {
        "sites": len(lab),
        "stable_share_50": float((top[50] == STABLE).mean()) if len(top[50]) else None,
        "new_10": int((top[10] == NEW).sum()),
        "new_50": int((top[50] == NEW).sum()),
        "new_100": int((top[100] == NEW).sum()),
        "new_fac_100": len(np.unique(fac[:100][lab[:100] == NEW])),
        "other_share_50": float((top[50] == OTHER).mean()) if len(top[50]) else None,
    }


def load(run_dir: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(sorted ids, scores [9, n], region index into NE) over all New England regions of a score run."""
    ids, sc, reg = [], [], []
    for r, region in enumerate(NE):
        ids.append(np.load(run_dir / "scores" / f"{region}.ids.npy"))
        sc.append(np.load(run_dir / "scores" / f"{region}.scores.npy"))
        reg.append(np.full(len(ids[-1]), r, np.int8))
    all_ids = np.concatenate(ids)
    order = np.argsort(all_ids)
    return all_ids[order], np.concatenate(sc, axis=1)[:, order], np.concatenate(reg)[order]


def line(meta: dict, year: int, pct: float) -> float:
    return float(np.percentile(meta["calibration"][str(year)]["cell_scores"], pct))


def window(ids: np.ndarray, scores: np.ndarray, meta: dict, truth: Truth, a: int, b: int) -> dict:
    ia, ib = a - YEARS[0], b - YEARS[0]
    sa, sb = scores[ia], scores[ib]
    out: dict = {"new_facilities": truth.new_count(a, b), "b": {}, "c": {}, "d": {}}
    for p in PCTS:
        lb, la = line(meta, b, p), line(meta, a, p)
        on_b = np.flatnonzero(sb >= lb)
        peaks, _ = sites(ids[on_b], sb[on_b])
        out["b"][str(p)] = metrics(*truth.label(peaks, a, b))
        # (d): re-rank (b)'s top sites by the change at their peak cell
        top = peaks[:TOP_N]
        pos = np.searchsorted(ids, top)
        order = np.argsort(-(sb[pos] - sa[pos]), kind="stable")
        out["d"][str(p)] = metrics(*truth.label(top[order], a, b))
        delta = sb[on_b] - sa[on_b]
        for m in MARGINS:
            keep = (sa[on_b] < la) & (delta >= m)
            c_peaks, _ = sites(ids[on_b[keep]], delta[keep])
            out["c"][f"{p}/{m}"] = metrics(*truth.label(c_peaks, a, b))
    return out


def go(res: dict) -> dict:
    """Plan §6.5 on one window: per (p, margin) of (c) against (b) at the same p."""
    out = {}
    for key, c in res["c"].items():
        b = res["b"][key.split("/")[0]]
        halves = c["stable_share_50"] is not None and c["stable_share_50"] <= 0.5 * b["stable_share_50"]
        keeps = c["new_fac_100"] >= 0.7 * b["new_fac_100"]
        out[key] = {"halves_stable": bool(halves), "keeps_70": bool(keeps), "go": bool(halves and keeps)}
    return out


def table(res: dict) -> str:
    lines = [f"# Go / no-go (plan §6.5), run {res['run_id']}", ""]
    for name, per_draw in res["windows"].items():
        w0 = per_draw[0]
        lines += [
            f"## {name} {w0['A']}→{w0['B']} {w0['state'] or 'New England'} ({w0['new_facilities']} new facilities in "
            "USPVDB)",
            "",
            "| method | stable share top 50 | new in top 10 / 50 / 100 | new facilities top 100 | other top 50 | go |",
            "|---|---|---|---|---|---|",
        ]
        keys = (
            [("b", str(p)) for p in PCTS]
            + [("d", str(p)) for p in PCTS]
            + [("c", f"{p}/{m}") for p in PCTS for m in MARGINS]
        )
        for meth, key in keys:
            ms = [d[meth][key] for d in per_draw]
            gos = [d["go"][key]["go"] for d in per_draw] if meth == "c" else None

            def span(k: str, pct: bool = False, ms: list = ms) -> str:
                v = [m[k] for m in ms if m[k] is not None]
                if not v:
                    return "—"
                fmt = (lambda x: f"{100 * x:.0f} %") if pct else (lambda x: f"{x:.0f}")
                return fmt(np.mean(v)) + (f" ({fmt(min(v))} to {fmt(max(v))})" if len(v) > 1 else "")

            label = {"b": "(b) static, p", "d": "(d) top-1k re-rank, p", "c": "(c) change, p/margin"}[meth] + key
            new = f"{span('new_10')} / {span('new_50')} / {span('new_100')}"
            lines.append(
                f"| {label} | {span('stable_share_50', True)} | {new} "
                f"| {span('new_fac_100')} | {span('other_share_50', True)} | "
                + ("" if gos is None else f"{sum(gos)} of {len(gos)}")
                + " |"
            )
        lines.append("")
    lines.append(
        "Mean over seed draws (range in brackets). go = draws where (c) at least halves (b)'s stable share in the top "
        "50 (same p) and finds at least 70 % as many new facilities in its top 100. Sites on only don't-care "
        "footprints are dropped before ranking metrics; 'other' = peak on no USPVDB footprint (false positive "
        "or unlisted site)."
    )
    return "\n".join(lines) + "\n"


def samples(sr: Path, run_id: str, n_b: int = 20, n_c: int = 40) -> dict:
    """NAIP check of T2b (plan §6.3 "registry gaps"): the top sites of (b) and (c) at p10, margin 0, first draw."""
    a, b = WINDOWS["T2b"][:2]
    meta = json.loads((sr / "seeds.json").read_text())
    ids, scores, reg = load(sr)
    sa, sb = scores[a - YEARS[0]], scores[b - YEARS[0]]
    del scores
    lb, la = line(meta, b, DEFAULT[0]), line(meta, a, DEFAULT[0])
    on_b = np.flatnonzero(sb >= lb)
    keep = sa[on_b] < la
    truth = Truth()
    names = {NEW: "new", STABLE: "stable", OTHER: "no USPVDB site", DROP: "don't-care"}
    bands = []
    for label, (peaks, _), k in (
        ("(c) change: top sites", sites(ids[on_b[keep]], (sb - sa)[on_b[keep]]), n_c),
        ("(b) year-B search: top sites", sites(ids[on_b], sb[on_b]), n_b),
    ):
        lab, _ = truth.label(peaks, a, b)
        peaks = peaks[lab != DROP][:k]
        lab = lab[lab != DROP][:k]
        cells = []
        for rank, (pk, lb_) in enumerate(zip(peaks, lab, strict=True), start=1):
            pos = int(np.searchsorted(ids, pk))
            lon, lat = centre_lonlat(int(pk))
            cells.append(
                {
                    "id": int(pk),
                    "state": NE[reg[pos]],
                    "cos": 0.0,
                    "lonlat": (lon, lat),
                    "tag": f"#{rank} {names[int(lb_)]}, s {a} {sa[pos]:.2f} → {b} {sb[pos]:.2f}",
                }
            )
        bands.append(
            {
                "label": label,
                "note": f"{len(cells)} sites, don't-care dropped",
                "lo": 0,
                "hi": 0,
                "share": 0,
                "cells": cells,
            }
        )
    return {
        "run_id": run_id,
        "a": a,
        "b": b,
        "cells": len(ids),
        "bands": bands,
        "page_title": "Solar Built 2018-2023",
        "title": "Solar farms built between 2018 and 2023: what the change search and the plain search return",
        "lede": f"Top-ranked sites over all of New England (seed draw {meta['args']['draw']}, line p{DEFAULT[0]}) on "
        f"NAIP {a} (left) and {b} (right); the yellow square is the site's peak 40 m cell. Labels: rank, USPVDB "
        "status of the peak cell (new = built in 2019-2022, stable = before 2018, no USPVDB site = a false positive "
        "or a site the registry misses), and the solar score in both years.",
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("score_runs", type=Path, nargs="+")
    p.add_argument("--samples", action="store_true", help="only write NAIP samples of T2b for the first score run")
    args = p.parse_args()
    if args.samples:
        with run() as run_id:
            path = WORK / f"gonogo-samples-{run_id}.json"
            path.write_text(json.dumps(samples(args.score_runs[0], run_id), indent=1))
            print(path)
        return
    truths = {None: Truth(), "ME": Truth("ME")}
    with run() as run_id:
        res: dict = {"run_id": run_id, "score_runs": [r.name for r in args.score_runs], "windows": {}}
        for sr in args.score_runs:
            meta = json.loads((sr / "seeds.json").read_text())
            ids, scores, reg = load(sr)
            for name, (a, b, state) in WINDOWS.items():
                if state:  # search only the state's cells, against only its facilities
                    sel = np.flatnonzero(reg == NE.index(f"US-{state}"))
                    w = window(ids[sel], scores[:, sel], meta, truths[state], a, b)
                else:
                    w = window(ids, scores, meta, truths[state], a, b)
                w |= {"A": a, "B": b, "state": state, "score_run": sr.name, "draw": meta["args"]["draw"]}
                w["go"] = go(w)
                res["windows"].setdefault(name, []).append(w)
                log.info("window", extra={"window": name, "draw": w["draw"], "go_default": w["go"]["10/0.0"]})
            del scores, reg
        WORK.mkdir(parents=True, exist_ok=True)
        path = WORK / f"gonogo-{run_id}.json"
        path.write_text(json.dumps(res, indent=1))
        path.with_suffix(".md").write_text(table(res))
        print(path)


if __name__ == "__main__":
    main()
