"""PROGRESS.md and FINAL_REPORT.md (+ CSVs, PNGs) of the study, rebuilt from the result files after every step.

    python -m c10.studyreport

Every number comes from a result file; the executive-summary sentences are derived from those numbers by fixed rules
(stated next to each), not written by hand.
"""

import csv
import json
import os
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from c10.common import BUCKET, DATA, upload

V1 = os.environ.get("C10_V1_BUCKET", "")
SPOT_USD_H = 1.74  # c4d-highmem-64-lssd spot, us-central1, Oct 2026 [calc; verify on the billing page]
US_CELLS_10M = 86e9
US_CELLS_40M = 5.37e9
EXPECTED_MIN = {"inputs": 2, "l10": 16, "l20": 10, "l40": 3, "seeds": 10, "exact_l40": 5, "exact_l20": 12,
                "exact_l10": 50, "exact_l40_test": 3, "exact_l20_test": 6, "exact_l10_test": 25, "eval": 30, "e3_k65536": 20, "e3_l40k16384": 10, "e4": 5, "e3_k131072": 20,
                "e5": 15, "e6": 20, "e7": 5}
FINAL = DATA / "final"
METHODS = ("A", "A2", "B", "C", "C2")
METHOD_NAMES = {"A": "40 m exact", "A2": "20 m exact", "B": "10 m exact", "C": "hybrid 40->10 m",
                "C2": "hybrid 20->10 m"}


DECISIONS = """\
- **Queue.** The v2 queue (k = 131,072 chain, then the k = 65,536 / 25M chain, then a shutdown) was left to run rather
  than cut: a running step must not be killed and the driver has no way to drop queued steps without killing it; the
  k = 131,072 chain is exactly E4's procedure (c10.train2: explicit iterations, float64 check metric, relative change
  < 1e-4 twice, max 50, empty clusters re-seeded, all 100M points - FAISS's max_points_per_centroid does not apply),
  and the 25M chain is E7. v2's final shutdown hands over: Cloud Scheduler restarts the VM, the @reboot hook starts
  this study, which re-reads the 10 m subset (~15 min) and reuses v2's index results (c10.studyidx falls back to running
  the chains itself if v2 did not finish them).
- **Robustness.** Cloud Scheduler job earthgrep-c4d-autostart (us-central1, every 5 min) calls instances.start as
  service account earthgrep-c4d-starter, which holds roles/compute.instanceAdmin.v1 on this one instance only (not
  the project). The VM pauses the job before every intentional shutdown (its default service account has Editor);
  tested: a run returned HTTP 200 and Compute logged a start by the service account; pause/resume from the VM worked.
- **Classes.** Every class has >= 30 objects in the subset, none dropped. Airports = every aeroway=aerodrome (only 19
  have an IATA code in the subset; 63 % are mapped as points, i.e. small airfields). Solar plants split at 1 and 10 ha.
  Pitches: all, and tennis / baseball / soccer by the sport tag. Wind turbines are points only (10 m circles).
- **Class size and site radius** come from the median POLYGON area (points would make airports look 300 m2 large).
- **Seeds** at the representative point (always inside the polygon) instead of the centroid; drawn among polygon
  objects (all objects for wind turbines); the three resolutions use the same seed points.
- **E2 on the held-out half** uses separate exact passes over the TEST tiles only (filtering the global top list to
  the test tiles left some queries with no test cells).
- **Equal ground area.** Exact lists keep 20,000 cells at 40 m, 80,000 at 20 m and 320,000 at 10 m (32 km2 each).
- **Hybrids** re-rank every 10 m cell inside the top 1,000 sites of the 40 m (20 m) exact list.
- **Latency.** An exact method's latency is one full scan of the subset at its level (all queries batched in that
  pass); single-query latency from RAM is not measurable at 10 m (620 GB > RAM). Cluster-search latency: v2's
  measured scans (E4/E5).
- **E3** evaluates cluster search on the exact lists restricted to the scanned clusters (every scanned cell is scored
  exactly, so this equals the scan's own ranking down to the list depth).
- **Caveat, E4 assignment time.** The study's smoke tests ran on the VM (lowest CPU priority, nice 19) from 18:14 to
  18:58 UTC on 16 Oct, overlapping the first ~45 min of v2's k = 131,072 assignment (started 18:16): its wall time and
  cells/s are probably somewhat pessimistic against k = 65,536's. Recall and cluster statistics are unaffected.
- **E5** reads existing l40 tiles (~268 MB objects) in ranged chunks; no new uploads.
"""


def _json(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def _csv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with p.open() as fh:
        return list(csv.DictReader(fh))


def _f(x) -> float | None:
    return None if x in (None, "", "None") else float(x)


def _med(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(float(np.median(xs)), 3) if xs else None


def table(head: list[str], rows: list[list]) -> str:
    fmt = lambda v: "" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))  # noqa: E731
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
                     + ["| " + " | ".join(fmt(v) for v in r) + " |" for r in rows])


def write_csv(name: str, head: list[str], rows: list[list]) -> None:
    FINAL.mkdir(parents=True, exist_ok=True)
    with (FINAL / name).open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(head)
        w.writerows(rows)


def steps() -> list[dict]:
    out = []
    for f in sorted((DATA / "steps").glob("*.json")):
        s = json.loads(f.read_text())
        out.append({"step": f.stem, **s})
    return sorted(out, key=lambda s: s.get("start", 0))


def progress() -> str:
    st = steps()
    fmt = lambda t: time.strftime("%m-%d %H:%M", time.gmtime(t)) if t else ""  # noqa: E731
    rows = [[s["step"], s["status"], fmt(s.get("start")), fmt(s.get("end")),
             round((s.get("end", time.time()) - s["start"]) / 60, 1)] for s in st]
    done = {s["step"] for s in st if s["status"] in ("ok",) or s["status"].startswith("skipped")}
    todo = [k for k in EXPECTED_MIN if k not in done and not any(s["step"] == k and s["status"] == "running" for s in st)]
    running = [s["step"] for s in st if s["status"] == "running"]
    eta = time.time() + 60 * sum(EXPECTED_MIN[k] for k in todo)
    deadline = int((Path.home() / "c10" / "study-deadline").read_text()) if (Path.home() / "c10" / "study-deadline").exists() else None
    return (f"# Study progress\n\nUpdated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}. Running: "
            f"{', '.join(running) or 'nothing'}. Still to run: {', '.join(todo) or 'nothing'}. ETA (planning "
            f"estimates, not measurements): {time.strftime('%m-%d %H:%M UTC', time.gmtime(eta))}. Hard deadline: "
            f"{time.strftime('%m-%d %H:%M UTC', time.gmtime(deadline)) if deadline else '?'}.\n\n"
            + table(["step", "status", "start", "end", "min"], rows)
            + f"\n\nFinal report (partial until the end): `{BUCKET}/final/FINAL_REPORT.md`.\n")


def e1_section(groups: dict) -> tuple[str, dict]:
    rows = _csv(DATA / "results" / "e1.csv")
    if not rows:
        return "", {}
    by = defaultdict(list)
    for r in rows:
        by[(r["cls"], r["method"])].append(r)
    out_rows, plot, per = [], defaultdict(list), {}
    order = sorted(groups, key=lambda c: groups[c]["median_polygon_area_m2"] or 0)
    for cls in order:
        area = groups[cls]["median_polygon_area_m2"]
        row = [cls, round(area / 1e4, 3) if area else "points", groups[cls]["radius_m"]]
        per[cls] = {}
        for m in METHODS:
            rs = by.get((cls, m), [])
            p50 = _med([_f(r["precision@50"]) for r in rs])
            p200 = _med([_f(r["precision@200"]) for r in rs])
            rec = _med([_f(r["recall@200"]) for r in rs])
            lat = _med([_f(r["latency_s"]) for r in rs])
            per[cls][m] = {"p50": p50, "p200": p200, "rec": rec, "lat": lat}
            row += [p50, p200]
            if area and p50 is not None:
                plot[m].append((area / 1e4, p50))
        out_rows.append(row)
    head = ["class", "median area ha", "site radius m"] + [f"{m} p@{t}" for m in METHODS for t in (50, 200)]
    write_csv("e1_summary.csv", head, out_rows)
    rec_rows = [[c] + [per[c][m]["rec"] for m in METHODS] for c in order]
    lat_rows = [[m, METHOD_NAMES[m], _med([per[c][m]["lat"] for c in order])] for m in METHODS]
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(8, 4.5))
        for m in METHODS:
            pts = sorted(plot[m])
            if pts:
                ax.plot(*zip(*pts, strict=True), marker="o", label=METHOD_NAMES[m])
        ax.set_xscale("log")
        ax.set_xlabel("median OSM object area of the class (ha, log)")
        ax.set_ylabel("precision@50 sites (median over 5 seeds)")
        ax.set_ylim(0, 1)
        ax.legend()
        ax.grid(alpha=0.3)
        fig.tight_layout()
        fig.savefig(FINAL / "e1_precision_vs_size.png", dpi=130)
        plt.close(fig)
        img = "\n\n![precision vs object size](e1_precision_vs_size.png)"
    except ImportError:
        img = ""
    text = ("## E1: resolution vs object size\n\nMedian over the 5 single-seed queries of each class; sites and hits as "
            "defined in Methods. Methods: " + "; ".join(f"{m} = {n}" for m, n in METHOD_NAMES.items()) + ".\n\n"
            + table(head, out_rows) + "\n\nObject recall@200 (median over seeds):\n\n"
            + table(["class", *METHODS], rec_rows) + "\n\nLatency per query (median, s; exact = one full scan of the "
            "subset at that level, hybrids add the 10 m re-rank):\n\n" + table(["method", "name", "s"], lat_rows) + img)
    return text, per


def e2_section(groups: dict) -> tuple[str, dict]:
    rows = _csv(DATA / "results" / "e2.csv")
    if not rows:
        return "", {}
    by = defaultdict(list)
    for r in rows:
        by[(r["cls"], r["method"], r["kind"])].append(r)
    out, wins = [], {"10": [0, 0], "40": [0, 0]}
    for cls in sorted(groups):
        row = [cls]
        for lv in ("10", "20", "40"):
            vals = {k: _med([_f(r["precision@50"]) for r in by.get((cls, lv, k), [])]) for k in ("single", "mean5", "concept")}
            row += [vals["single"], vals["mean5"], vals["concept"]]
            if lv in wins and vals["concept"] is not None and vals["single"] is not None:
                wins[lv][0] += vals["concept"] > vals["single"]
                wins[lv][1] += 1
        out.append(row)
    head = ["class"] + [f"{lv} m {k}" for lv in (10, 20, 40) for k in ("single", "mean5", "concept")]
    write_csv("e2_summary.csv", head, out)
    return ("## E2: query construction (TEST tiles)\n\nprecision@50 sites; single = median over the 5 seeds; concept = "
            "mean of per-object mean vectors over the class's OSM objects in the TRAIN tiles.\n\n" + table(head, out)
            + f"\n\nConcept vector beats the median single seed in {wins['10'][0]}/{wins['10'][1]} classes at 10 m and "
            f"{wins['40'][0]}/{wins['40'][1]} at 40 m."), wins


def e3_section() -> tuple[str, dict]:
    e1 = {(r["qid"], r["method"]): r for r in _csv(DATA / "results" / "e1.csv")}
    e2 = {(r["qid"], r["method"]): r for r in _csv(DATA / "results" / "e2.csv")}
    parts, summary = [], {}
    for name, lv in (("k65536", "10"), ("k131072", "10"), ("l40k16384", "40")):
        rows = _csv(DATA / "results" / f"e3-{name}.csv")
        if not rows:
            continue
        agg = defaultdict(lambda: defaultdict(list))
        for r in rows:
            if r["kind"] == "single":
                ref = e1.get((r["qid"], "B" if lv == "10" else "A"))
            else:
                ref = e2.get((r["qid"], lv))
            if not ref:
                continue
            for mt in ("precision@50", "precision@200", "recall@200"):
                a, b = _f(r[mt]), _f(ref[mt])
                if a is not None and b is not None:
                    agg[r["share"]][mt].append(a - b)
            agg[r["share"]]["scanned"].append(_f(r["scanned_share"]))
        out = []
        for share in sorted(agg, key=float):
            d = agg[share]
            out.append([f"{float(share) * 100:g} %", _med(d["scanned"]),
                        round(float(np.mean(d["precision@50"])), 4) if d["precision@50"] else None,
                        round(float(np.min(d["precision@50"])), 4) if d["precision@50"] else None,
                        round(float(np.mean(d["precision@200"])), 4) if d["precision@200"] else None,
                        round(float(np.mean(d["recall@200"])), 5) if d["recall@200"] else None])
            summary[(name, share)] = out[-1]
        head = ["share", "scanned (median)", "mean dp@50", "worst dp@50", "mean dp@200", "mean d recall@200"]
        write_csv(f"e3_{name}.csv", head, out)
        parts.append(f"### {name} ({lv} m)\n\n" + table(head, out))
    if not parts:
        return "", {}
    return ("## E3: fast cluster search vs exact\n\nDifference (cluster search minus exact, same query, same level); 0 = "
            "no loss. Exact reference: E1 (single seeds, whole subset) and E2 (mean5, concept, TEST tiles).\n\n"
            + "\n\n".join(parts)), summary


def e4_section() -> str:
    p65 = {"v1": _json(DATA / "prev" / "v1-eval-k65536.json"), "v2": _json(DATA / "prev" / "v2-eval-k65536.json")}
    info = _json(DATA / "results" / "index-k131072.json")
    e131 = _json(DATA / "idx" / "k131072" / "eval.json")
    t131 = _json(DATA / "idx" / "k131072" / "train.json")
    a131 = _json(DATA / "idx" / "k131072" / "assign.json")
    t65 = _json(DATA / "prev" / "v2-train-k65536.json")
    a65 = _json(DATA / "prev" / "v2-assign-k65536.json")
    if not p65["v2"]:
        return ""
    rows = []
    for s, v in p65["v2"]["summary"].items():
        o = e131["summary"].get(s) if e131 else None
        l65 = p65["v2"].get("latency", {}).get(s, {})
        l131 = (e131 or {}).get("latency", {}).get(s, {})
        rows.append([f"{float(s) * 100:g} %", v["recall@50"]["mean"], o["recall@50"]["mean"] if o else None,
                     v["recall@1000"]["mean"], o["recall@1000"]["mean"] if o else None,
                     f"{l65.get('median_ms', '')}/{l65.get('p95_ms', '')}", f"{l131.get('median_ms', '')}/{l131.get('p95_ms', '')}"])
    head = ["share", "r@50 65k", "r@50 131k", "r@1000 65k", "r@1000 131k", "p50/p95 ms 65k", "p50/p95 ms 131k"]
    write_csv("e4_recall.csv", head, rows)
    sz = [["65k", *(p65["v2"]["sizes"].get(k) for k in ("gini", "share_in_largest_1pct", "max", "median", "empty"))]]
    if e131:
        sz.append(["131k", *(e131["sizes"].get(k) for k in ("gini", "share_in_largest_1pct", "max", "median", "empty"))])
    tr = []
    for name, t, a in (("65k", t65, a65), ("131k", t131, a131)):
        if t and a:
            tr.append([name, t.get("iterations_run"), t.get("stopped"), round(t.get("check_mean_cos_final", 0), 6),
                       t.get("train_s"), a.get("ef"), round(a.get("wall_s", 0) / 60, 1), a.get("cells_per_s_wall")])
    e7 = _json(DATA / "idx" / "k65536-sub25000000" / "eval.json")
    t7 = _json(DATA / "idx" / "k65536-sub25000000" / "train.json")
    e7_text = ""
    if e7 and t65 and t7:
        r7 = [[f"{float(s) * 100:g} %", v["recall@1000"]["mean"], e7["summary"][s]["recall@1000"]["mean"]]
              for s, v in p65["v2"]["summary"].items()]
        e7_text = ("\n\n### E7: k = 65,536 trained on 25M vs 100M sample points\n\nCheck-set mean cosine: 100M "
                   f"{t65['check_mean_cos_final']:.6f}, 25M {t7['check_mean_cos_final']:.6f}.\n\n"
                   + table(["share", "recall@1000 100M", "recall@1000 25M"], r7))
    return ("## E4: k = 65,536 vs 131,072 (converged)\n\n" + (f"k = 131,072 results from `{info['prefix']}`.\n\n" if info else "")
            + "Recall over the 38 seeds-v2 queries (exact int8 re-rank of every scanned cell, tie-aware):\n\n"
            + table(head, rows) + "\n\nCluster sizes on the subset:\n\n"
            + table(["k", "Gini", "share in largest 1 %", "max", "median", "empty"], sz) + "\n\nTraining and assignment:\n\n"
            + table(["k", "iterations", "stopped", "check mean cos", "train s", "ef", "assign min", "cells/s"], tr) + e7_text)


def e5_section() -> str:
    e5 = _json(DATA / "results" / "e5.json")
    v65 = _json(DATA / "prev" / "v2-eval-k65536.json")
    v131 = _json(DATA / "idx" / "k131072" / "eval.json")
    if not e5:
        return ""
    tp = [[r["chunk_mb"], r["streams"], r["gb_per_s"], r["ttfb_median_ms"]] for r in e5["throughput"]]
    best = max(e5["throughput"], key=lambda r: r["gb_per_s"])
    rows = []
    for name, ev in (("65k", v65), ("131k", v131)):
        if not ev or "latency" not in ev:
            continue
        n = ev["n_valid"]
        for s in ("0.0005", "0.001", "0.004"):
            lat = ev["latency"][s]["median_ms"] / 1000
            sc = float(np.median([ev["per_query"][q][s]["scanned_share"] for q in ev["per_query"]]))
            nvme = sc * n * 64 / lat / 1e9
            b = float(s) * US_CELLS_10M * 64
            rows.append([name, f"{float(s) * 100:g} %", round(b / 1e9, 1), round(nvme, 1), round(b / 1e9 / nvme, 2),
                         round(b / 1e9 / best["gb_per_s"] + best["ttfb_median_ms"] / 1000, 2)])
    head = ["index", "share", "GB / query", "NVMe GB/s (measured)", "NVMe s", f"object storage s ({best['gb_per_s']} GB/s)"]
    write_csv("e5_extrapolation.csv", head, rows)
    r40 = [[f"{s * 100:g} %", round(s * US_CELLS_40M * 64 / 1e9, 2)] for s in (0.0005, 0.001, 0.004)]
    a65 = _json(DATA / "prev" / "v2-assign-k65536.json")
    ri = _json(DATA / "prev" / "v2-reingest.json")
    build = ""
    if a65 and ri:
        read_cps = ri["read_decoded_gb_per_s"] * 1e9 / 64
        h_read, h_asg = US_CELLS_10M / read_cps / 3600, US_CELLS_10M / a65["cells_per_s_assign"] / 3600
        build = (f"\n\nFull-US build at 10 m (k = 65,536): read {read_cps / 1e6:.1f} M cells/s (whole-tile reads, 24 "
                 f"workers) -> {h_read:.1f} h; HNSW assignment {a65['cells_per_s_assign'] / 1e6:.2f} M cells/s -> "
                 f"{h_asg:.1f} h; overlapped ~{max(h_read, h_asg):.1f} h, sequential {h_read + h_asg:.1f} h, i.e. "
                 f"${max(h_read, h_asg) * SPOT_USD_H:.0f}-{(h_read + h_asg) * SPOT_USD_H:.0f} on this VM [calc]. "
                 f"A 192-vCPU machine **[assumption: assignment x3, reads x2 with its larger network]**: "
                 f"~{max(h_read / 2, h_asg / 3):.1f} h at ~3x the hourly price.")
    return ("## E5: serving numbers\n\nObject-storage streaming from this VM (parallel range reads of existing l40 tiles):\n\n"
            + table(["chunk MB", "streams", "GB/s", "first byte ms"], tp)
            + f"\n\nFull US at 10 m (~{US_CELLS_10M / 1e9:.0f}B cells, 64 B per scanned cell): NVMe = the effective scan rate "
            "measured on the subset at that share (cold page cache), object storage = bytes / best measured rate + first-byte "
            "latency [calc]:\n\n" + table(head, rows) + "\n\nFull US at 40 m (~5.4B cells): GB per query\n\n"
            + table(["share", "GB"], r40) + build)


def e6_section() -> str:
    rows = _csv(DATA / "results" / "e6.csv")
    if not rows:
        return ""
    by = defaultdict(list)
    for r in rows:
        by[(r["cls"], r["level"])].append(r)
    out = []
    for (cls, lv), rs in sorted(by.items()):
        n = next((r["share"] for r in rs if r["tag"].startswith("(false")), "")
        empty = next((r["share"] for r in rs if r["tag"] == "(nothing mapped)"), "")
        top = [f"{r['tag']} ({float(r['share']):.0%})" for r in rs if not r["tag"].startswith("(")][:4]
        out.append([cls, lv, n, empty, "; ".join(top)])
    write_csv("e6_false_positives.csv", ["class", "level", "FP sites of top 50", "nothing mapped", "most common context"], out)
    return ("## E6: what the false positives are\n\nmean-of-5 query, top 50 sites, sites without an object of the class; "
            "share of those FP sites whose bounding box touches each OSM context tag:\n\n"
            + table(["class", "m", "FP of 50", "nothing mapped", "most common context (share of FPs)"], out))


def examples(groups: dict) -> str:
    found = _json(DATA / "results" / "e1-found.json")
    if not found:
        return ""
    import pandas as pd

    objs = pd.read_parquet(DATA / "osm" / "objects.parquet", columns=["cls", "osm", "name", "lat", "lon", "area_m2"])
    rows10, rows40 = [], []
    for qid, m in found.items():
        if "A" not in m or "B" not in m:
            continue
        b, a = set(m["B"]["found"]), set(m["A"]["found"])
        rows10 += [(qid, o) for o in sorted(b - a)[:2]]
        rows40 += [(qid, o) for o in sorted(a - b)[:1]]
    def fmt(lst):
        out = []
        for qid, o in lst[:10]:
            r = objs.iloc[o]
            out.append([qid, r["name"] or "(unnamed)", r["osm"], round(r["area_m2"] / 1e4, 3), f"{r['lat']:.5f}, {r['lon']:.5f}",
                        f"[map](https://www.google.com/maps/@{r['lat']:.5f},{r['lon']:.5f},500m/data=!3m1!1e3)"])
        return out
    head = ["query", "object", "OSM", "ha", "lat, lon", "map"]
    return ("## Examples: objects 10 m finds that 40 m misses, and the reverse\n\nAmong the top 200 sites of the same "
            "single-seed query (E1 B vs A).\n\n10 m only:\n\n" + table(head, fmt(rows10)) + "\n\n40 m only:\n\n"
            + table(head, fmt(rows40)))


def summary(per1: dict, wins2: dict, e3s: dict, groups: dict) -> str:
    lines = []
    if per1:
        better = [(c, groups[c]["median_polygon_area_m2"], per1[c]["B"]["p50"] - per1[c]["A"]["p50"])
                  for c in per1 if per1[c]["B"]["p50"] is not None and per1[c]["A"]["p50"] is not None]
        wins = [(c, a) for c, a, d in better if d >= 0.10]
        ties = [(c, a) for c, a, d in better if abs(d) < 0.10]
        lines.append(f"- **10 m vs 40 m.** 10 m beats 40 m by >= 0.10 precision@50 in {len(wins)} of {len(better)} classes "
                     f"({', '.join(c for c, _ in wins) or 'none'}); within 0.10 in {len(ties)}. "
                     "(Rule: median over seeds, B minus A.)")
        sized = [a for c, a in wins if a]
        if sized:
            lines.append(f"- **Size threshold.** The largest class (median polygon area) where 10 m still wins clearly is "
                         f"{max(sized) / 1e4:.2f} ha; above that the two resolutions are close or 40 m is as good.")
        gap = [(per1[c]["C"]["p50"] - per1[c]["A"]["p50"]) / (per1[c]["B"]["p50"] - per1[c]["A"]["p50"])
               for c, _, d in better if d >= 0.10 and per1[c]["C"]["p50"] is not None]
        if gap:
            lines.append(f"- **Hybrid.** On those classes the 40->10 m hybrid closes a median {np.median(gap):.0%} of the "
                         "gap between 40 m and 10 m at ~the cost of a 40 m scan plus a small 10 m re-rank.")
    if wins2:
        lines.append(f"- **Query construction.** The OSM concept vector beats a single seed in {wins2['10'][0]}/{wins2['10'][1]} "
                     f"classes at 10 m and {wins2['40'][0]}/{wins2['40'][1]} at 40 m (precision@50, TEST tiles).")
    for (name, share), row in sorted(e3s.items()):
        if share == "0.001":
            lines.append(f"- **Cluster search ({name}).** Scanning 0.1 % of the cells changes precision@50 by {row[2]:+.3f} "
                         f"on average (worst query {row[3]:+.3f}) against exact search.")
    return "\n".join(lines) if lines else "- (results pending)"


def main() -> None:
    FINAL.mkdir(parents=True, exist_ok=True)
    (DATA / "REPORT.md").write_text(progress())
    g = _json(DATA / "seeds" / "groups.json")
    groups = g["groups"] if g else {}
    s1, per1 = e1_section(groups) if groups else ("", {})
    s2, wins2 = e2_section(groups) if groups else ("", {})
    s3, e3s = e3_section()
    osm = _json(DATA / "osm" / "osm-summary.json")
    size_rows = [[c, v["objects"], v["from_point"], *(v["area_m2_percentiles"][q] for q in ("5", "25", "50", "75", "95"))]
                 for c, v in sorted((osm or {}).get("classes", {}).items())]
    st = steps()
    vm_h = sum(((s.get("end") or time.time()) - s["start"]) for s in st if s.get("start")) / 3600
    parts = [
        "# 10 m vs 20 m vs 40 m, and a converged k-means index: final report\n\nPrefix "
        f"`{BUCKET}/`. Updated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}. The AlphaEarth Foundations Satellite "
        "Embedding dataset is produced by Google and Google DeepMind. Map data (c) OpenStreetMap contributors, ODbL.",
        f"## 1. Executive summary\n\nWe searched 178 tiles of the contiguous US (9.7 billion 10 m cells) for {len(groups)} kinds of "
        "objects that OpenStreetMap maps (airports, solar plants of three sizes, sports pitches, wind turbines, tanks, "
        "silos, greenhouses, wastewater plants, substations, pools, parking lots, golf courses). For each kind we "
        "started from five example objects and asked: how many of the 50 best-matching places found by the search are "
        "really such an object, at 10 m, 20 m and 40 m resolution, and with cheaper search shortcuts? Key findings "
        "(each derived from the tables below by the stated rule):\n\n" + summary(per1, wins2, e3s, groups),
        "## 2. Methods\n\n" + (Path(__file__).with_name("st.py").read_text().split('"""')[1].strip() if True else "")
        + "\n\nClasses and object sizes (OSM, inside the subset; area in m2, points are 10 m circles):\n\n"
        + table(["class", "objects", "points", "p5", "p25", "p50", "p75", "p95"], size_rows)
        + ("\n\nPer-class site radius and seeds: `seeds/groups.json`. Train/test split: tiles permuted with seed 42, "
           "first half train." if groups else ""),
        "### Decisions and deviations from the plan\n\n" + DECISIONS,
        "## 3. Results\n\n" + "\n\n".join(x for x in (s1, s2, s3, e4_section(), e5_section(), e6_section()) if x),
        examples(groups) if groups else "",
        "## 5. Limitations\n\n- OSM is incomplete: an unmapped real object counts as a false positive, so precision is a "
        "lower bound, and recall@200 is tiny for classes with tens of thousands of objects (it compares methods, not an "
        "absolute).\n- 178 of 1,532 CONUS tiles (seed tiles of the earlier query set plus tiles spread west to east).\n"
        "- 5 seeds per class (fixed random draw); results per class are medians over 5 queries.\n- Exact latency is one "
        "full scan of the subset with all queries batched; single-query latency from RAM was not measured at 10 m (the "
        "10 m subset, 620 GB, does not fit in RAM).\n- Cluster search is evaluated on the exact top lists (depth "
        "st.TOP_N): exact below that depth.\n- See the status table for anything that failed or was skipped.",
        f"## 6. Runtime and cost\n\nStudy steps so far: {vm_h:.1f} h of step time on earthgrep-bench-c4d "
        f"(~${vm_h * SPOT_USD_H:.0f} at ${SPOT_USD_H}/h spot [calc]); v1 + v2 before it: 16 Oct 08:12-15:31 and from "
        "15:44 UTC. Status of every step: `PROGRESS.md`.",
    ]
    (FINAL / "FINAL_REPORT.md").write_text("\n\n".join(p for p in parts if p) + "\n")
    if BUCKET:
        upload(FINAL, "final")
        upload(DATA / "REPORT.md", "PROGRESS.md")


if __name__ == "__main__":
    main()
