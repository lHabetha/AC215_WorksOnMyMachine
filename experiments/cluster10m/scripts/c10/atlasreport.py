"""ATLAS_REPORT.md + atlas.csv + plots from every completed atlas unit, and the PROGRESS.md text.

    python -m c10.atlasreport

Every number comes from the result files (results/p2, results/lo, perf/, labels/); summary sentences follow fixed rules
stated next to them. Headline metric: precision@50 over distinct sites for OBJECT concepts, cell precision@1,000 for
LANDCOVER concepts ("p50" below). Tiers: A >= 0.7, B 0.4-0.7, C < 0.4 (best method and resolution of the concept).
"""

import csv
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from c10 import atlasnotes
from c10.common import BUCKET, DATA, upload

SPOT_USD_H = 1.74  # c4d-highmem-64-lssd spot [calc]
EARLIER_H = (15.5167 - 8.2) + (22.4167 - 15.7333) + (0.8833 + 24 - 22.4667)  # v1, v2, study sessions (UTC) [calc]
OUT = DATA / "report"
METHODS = ("M1", "M2", "M2b_20", "M2b_50", "M3", "M4_k4", "M4_k8", "M5", "M6")
LEVELS = (40, 10)


def vm_hours() -> float:
    up = float(Path("/proc/uptime").read_text().split()[0]) / 3600 if Path("/proc/uptime").exists() else 0
    return round(EARLIER_H + up, 1)


def progress_md(plan, units: list[dict], done: set[str], running: str | None, cpu: float, note: str = "") -> str:
    total = len(units)
    n_done = sum(1 for u in units if u["id"] in done)
    rest = [u for u in units if u["id"] not in done]
    eta = time.time() + 60 * sum(u.get("expect", u["minutes"] / 2) for u in rest)
    phase = next((u["phase"] for u in rest), "-")
    h = vm_hours()
    by_phase = defaultdict(lambda: [0, 0])
    for u in units:
        by_phase[u["phase"]][1] += 1
        by_phase[u["phase"]][0] += u["id"] in done
    phases = "; ".join(f"{p}: {a}/{b}" for p, (a, b) in by_phase.items())
    return (f"# Atlas progress\n\nUpdated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}. {note}\n\n"
            f"- phase: {phase}; running: {running or '-'}\n- units done: {n_done} / {total} (plan complete: {plan.FINAL}); "
            f"by phase: {phases}\n- ETA of the listed units: {time.strftime('%m-%d %H:%M UTC', time.gmtime(eta)) if rest else '-'} "
            f"(planning estimates)\n- CPU busy: {cpu:.0%}\n- VM hours in the cluster10m runs so far: ~{h} h (~${h * SPOT_USD_H:.0f} "
            f"at ${SPOT_USD_H}/h spot [calc])\n- no fixed deadline; stall guard: graceful stop after 3 h without a finished unit "
            "and without a supervisor heartbeat\n- phases: " + "; ".join(plan.PHASES) +
            "\n- stop: create the folder `atlas/control/STOP` (graceful) or `atlas/control/STOP_NOW` (immediate) in the bucket.\n")


def _json(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def table(head: list[str], rows: list[list]) -> str:
    fmt = lambda v: "" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))  # noqa: E731
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
                     + ["| " + " | ".join(fmt(v) for v in r) + " |" for r in rows])


def headline(row: dict, typ: str) -> float | None:
    return row.get("precision@50") if typ == "object" else row.get("cell_precision@1000")


def collect(concepts: list[dict]) -> dict:
    """{concept: {level: {method: {"p50", "ap", "p200", "seed_p50": [...]}}}}"""
    out: dict = {}
    for c in concepts:
        from c10.atlascore import safe

        for lv in LEVELS:
            r = _json(DATA / "results" / "p2" / f"l{lv}" / f"{safe(c['id'])}.json")
            if not r:
                continue
            per: dict = {}
            for row in r["rows"]:
                m = row["method"]
                h = headline(row, c["type"])
                if m == "M1":
                    per.setdefault("M1", {"seed_p50": []})["seed_p50"].append(h)
                else:
                    per[m] = {"p50": h, "p200": row.get("precision@200"), "ap": row.get("ap@1000", row.get("ap_sample")),
                              "recall200": row.get("recall@200")}
            if "M1" in per:
                s = [x for x in per["M1"]["seed_p50"] if x is not None]
                per["M1"]["p50"] = float(np.mean(s)) if s else None
                per["M1"]["p50_sd"] = float(np.std(s)) if s else None
            out.setdefault(c["id"], {})[lv] = per
    return out


def _head(c: dict, row: dict) -> float | None:
    return row.get("precision@50") if c["type"] == "object" else row.get("cell_precision@1000")


def extras(c: dict) -> dict:
    """Per-concept numbers of P3-P5: transfer drop, zero-shot, feedback gain, M8, M7 gain, index loss, other levels."""
    from c10.atlascore import safe

    out: dict = {}
    f = safe(c["id"])
    for lv in (40, 10):
        tr = {}
        for d in ("east-to-west", "west-to-west", "west-to-east", "east-to-east"):
            r = _json(DATA / "results" / "transfer" / d / f"l{lv}" / f"{f}.json")
            if r:
                tr[d] = {x["method"]: _head(c, x) for x in r["rows"]}
        drops = [tr[b].get(m) - tr[a].get(m) for a, b in (("east-to-west", "west-to-west"), ("west-to-east", "east-to-east"))
                 for m in ("M5",) if a in tr and b in tr and tr[a].get(m) is not None and tr[b].get(m) is not None]
        out[f"transfer_drop_M5_{lv}m"] = round(float(np.mean(drops)), 4) if drops else None
        m9 = _json(DATA / "results" / "m9" / f"l{lv}" / f"{f}.json")
        if m9:
            for m in ("M9_lin_bge", "M9_mlp_bge", "M9b_bge", "M9_lin_minilm", "M9_mlp_minilm", "M9b_minilm"):
                v = [_head(c, x) for x in m9["rows"] if x["method"] == m]
                out[f"{m}_{lv}m"] = v[0] if v else None
        for tag in ("m10", "m10_from_m9"):
            fb = _json(DATA / "results" / tag / f"l{lv}" / f"{f}.json")
            if fb:
                for row in fb["rows"]:
                    rs = [x["residual_precision"] for x in row["rounds"]]
                    out[f"{tag}_{row['oracle']}_{lv}m_r0"] = rs[0]
                    out[f"{tag}_{row['oracle']}_{lv}m_r5"] = rs[-1]
        m7 = _json(DATA / "results" / "m7" / f"l{lv}" / f"{f}.json")
        if m7:
            v = {x["method"]: _head(c, x) for x in m7["rows"]}
            if v.get("M7_mlp_rerank") is not None and v.get("M6_top5000") is not None:
                out[f"m7_gain_{lv}m"] = round(v["M7_mlp_rerank"] - v["M6_top5000"], 4)
        ix = _json(DATA / "results" / "index" / f"l{lv}" / f"{f}.json")
        if ix:
            ex = next((_head(c, x) for x in ix["rows"] if x["index"] == "exact"), None)
            for x in ix["rows"]:
                if x["index"] != "exact" and ex is not None and _head(c, x) is not None:
                    out[f"index_loss_{x['index']}_{x['share']}"] = round(ex - _head(c, x), 4)
    m8 = _json(DATA / "results" / "m8" / "l10" / f"{f}.json")
    if m8:
        for x in m8["rows"]:
            out[f"{x['method']}_10m"] = _head(c, x)
    for lv in (20, 80, 160):
        r = _json(DATA / "results" / "p5lev" / f"l{lv}" / f"{f}.json")
        if r:
            for x in r["rows"]:
                out[f"p50_{x['method']}_{lv}m"] = _head(c, x)
    return out


def engine_rows() -> list[list]:
    """Median search time per P2 batch from the unit logs, split by engine (v3 deployed 2026-10-17T10:50Z)."""
    ends = {}
    mf = DATA / "manifest.jsonl"
    for line in mf.read_text().splitlines() if mf.exists() else []:
        r = json.loads(line)
        if r.get("rc") == 0:
            ends[r["id"]] = r["end"]
    groups: dict = {}
    for f in sorted((DATA / "logs").glob("p2_l*_b*.log")):
        if f.stem not in ends:
            continue
        done = [json.loads(x) for x in f.read_text().splitlines() if x.startswith("{") and '"batch done"' in x]
        if not done:
            continue
        b = done[-1]
        eng = "v3 processes" if ends[f.stem] >= "2026-10-17T10:50" else "v2 threads"
        groups.setdefault((b["level"], eng), []).append(b)
    out = []
    for (lv, eng), bs in sorted(groups.items()):
        out.append([f"{lv} m", eng, len(bs), int(np.median([b["queries"] for b in bs])),
                    round(float(np.median([b["search_s"] for b in bs])), 1), round(float(np.median([b["gmac"] for b in bs])), 1)])
    return out


def later_sections(rows: list[dict]) -> list[str]:
    """Report sections of P3-P7 from the atlas.csv rows and the result files."""
    parts = []

    def med(key: str) -> float | None:
        v = [r[key] for r in rows if r.get(key) is not None]
        return round(float(np.median(v)), 3) if v else None

    def n(key: str) -> int:
        return sum(r.get(key) is not None for r in rows)

    def mean(key: str) -> float | None:
        v = [r[key] for r in rows if r.get(key) is not None]
        return round(float(np.mean(v)), 3) if v else None

    fb = []
    for tag in ("m10", "m10_from_m9"):
        for lv in (40, 10):
            for o in ("clean", "noisy"):
                curves = []
                for p in (DATA / "results" / tag / f"l{lv}").glob("*.json") if (DATA / "results" / tag / f"l{lv}").exists() else []:
                    for row in json.loads(p.read_text())["rows"]:
                        if row["oracle"] == o:
                            curves.append([x["residual_precision"] for x in row["rounds"]])
                curves = [c for c in curves if all(v is not None for v in c)]
                if curves:
                    fb.append([tag, f"{lv} m", o, len(curves), *np.round(np.mean(curves, axis=0), 3).tolist()])
    if fb:
        parts.append("## P3/P4: relevance feedback (residual precision per round, mean over concepts)\n\n"
                     + table(["start", "level", "oracle", "concepts", *[f"round {i}" for i in range(len(fb[0]) - 4)]], fb))
    m8 = [[m, n(f"{m}_10m"), med(f"{m}_10m")] for m in ("M8_n1", "M8_n5", "M8_n20")]
    m8.append(["(M3 at 10 m)", n("p50_M3_10m"), med("p50_M3_10m")])
    m8.append(["(M5 at 10 m)", n("p50_M5_10m"), med("p50_M5_10m")])
    if any(r[1] for r in m8[:3]):
        parts.append("## P3: M8 cluster-label bridge (10 m, k = 65,536)\n\n" + table(["method", "concepts", "median headline"], m8))
    zs = []
    for lv in (40, 10):
        for m in ("M9_lin_bge", "M9_mlp_bge", "M9b_bge", "M9_lin_minilm", "M9_mlp_minilm", "M9b_minilm"):
            if n(f"{m}_{lv}m"):
                zs.append([f"{lv} m", m, n(f"{m}_{lv}m"), med(f"{m}_{lv}m"), mean(f"{m}_{lv}m")])
        if n(f"p50_M5_{lv}m"):
            zs.append([f"{lv} m", "oracle M5", n(f"p50_M5_{lv}m"), med(f"p50_M5_{lv}m"), mean(f"p50_M5_{lv}m")])
    if zs:
        parts.append("## P4: zero-shot text bridge vs lookup vs oracle\n\nM9_lin / M9_mlp: text embedding -> probe direction "
                     "learned on the other concept folds; M9b: the M5 probe of the nearest training concept by text.\n\n"
                     + table(["level", "method", "concepts", "median headline", "mean headline"], zs))
    lev = [[f"{lv} m", m, n(f"p50_{m}_{lv}m"), med(f"p50_{m}_{lv}m")] for lv in (10, 20, 40, 80, 160) for m in ("M3", "M5", "M6")
           if n(f"p50_{m}_{lv}m")]
    if lev:
        parts.append("## P5: resolution ladder (M3 / M5 / M6)\n\n" + table(["level", "method", "concepts", "median headline"], lev))
    other = []
    for lv in (40, 10):
        if n(f"transfer_drop_M5_{lv}m"):
            other.append([f"transfer drop M5 (in-domain - cross-domain), {lv} m", n(f"transfer_drop_M5_{lv}m"), med(f"transfer_drop_M5_{lv}m"), mean(f"transfer_drop_M5_{lv}m")])
        if n(f"m7_gain_{lv}m"):
            other.append([f"M7 MLP re-rank gain over M6 top 5,000, {lv} m", n(f"m7_gain_{lv}m"), med(f"m7_gain_{lv}m"), mean(f"m7_gain_{lv}m")])
    for k in sorted({k for r in rows for k in r if k.startswith("index_loss_")}):
        other.append([k.replace("index_loss_", "index loss (exact - index) ").replace("_", " share "), n(k), med(k), mean(k)])
    if other:
        parts.append("## P5: transfer, re-rank, index check\n\n" + table(["measure", "concepts", "median", "mean"], other))
    comp = _json(DATA / "results" / "compose" / "compose.json")
    if comp:
        crow = [[r["pair"], r["method"], r.get("precision@50"), r.get("precision@200")] for r in comp["rows"]]
        parts.append("## P5: composition (40 m)\n\n" + table(["pair", "method", "p@50", "p@200"], crow))
    if (DATA / "gallery" / "index.html").exists():
        parts.append(f"## P6: gallery\n\n`{BUCKET}/gallery/index.html` (NAIP chips of the top TEST sites, hits green, misses red).")
    ch = _json(DATA / "results" / "p7" / "change.json")
    if ch:
        crow = [[k, *(v.get(x) for x in ("precision@50", "precision@200", "new_plant_recall@200", "new_plant_recall@1000"))]
                for k, v in ch["scores"].items()]
        parts.append(f"## P7: change detection 2018 -> 2024 (10 m, all subset tiles)\n\nNew EIA plants (operating year "
                     f"2019-2024): {ch['new_plants']}.\n\n" + table(["score", "p@50", "p@200", "recall@200", "recall@1000"], crow))
    obj = [r for r in rows if r["type"] == "object" and r.get("median_area_m2")]
    floor = []
    for lv in (40, 10):
        for lo_, hi in ((0, 1e2), (1e2, 1e3), (1e3, 1e4), (1e4, 1e5), (1e5, 1e9)):
            v = [r.get(f"p50_M5_{lv}m") for r in obj if lo_ <= r["median_area_m2"] < hi and r.get(f"p50_M5_{lv}m") is not None]
            if v:
                floor.append([f"{lv} m", f"{lo_:g}-{hi:g} m2", len(v), round(float(np.median(v)), 3), sum(x >= 0.4 for x in v)])
    if floor:
        parts.append("## Size floor (M5 probe, objects by median polygon area)\n\nA size class is 'searchable' when its "
                     "median precision@50 reaches 0.4 (tier B).\n\n" + table(["level", "median area", "concepts", "median p@50",
                                                                                 "concepts >= 0.4"], floor))
    return parts


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    cfile = _json(DATA / "labels" / "concepts.json") or {"concepts": [], "dropped": {}, "sources": {}}
    cs = cfile["concepts"]
    res = collect(cs)
    rows, tiers = [], defaultdict(list)
    for c in cs:
        if c["id"] not in res:
            continue
        best = (None, None, -1.0)
        for lv, per in res[c["id"]].items():
            for m, v in per.items():
                if v.get("p50") is not None and v["p50"] > best[2]:
                    best = (m, lv, v["p50"])
        tier = "A" if best[2] >= 0.7 else ("B" if best[2] >= 0.4 else "C")
        tiers[tier].append(c["name"])
        r = {"concept": c["id"], "name": c["name"], "source": c["source"], "type": c["type"],
             "n_train": c["n"]["train"], "n_test": c["n"]["test"], "median_area_m2": c.get("median_area_m2"),
             "point_dominated": c.get("point_dominated"), "best_method": best[0], "best_level_m": best[1],
             "best_p50": round(best[2], 4), "tier": tier}
        for lv in LEVELS:
            for m in METHODS:
                v = res[c["id"]].get(lv, {}).get(m, {})
                r[f"p50_{m}_{lv}m"] = None if v.get("p50") is None else round(v["p50"], 4)
                r[f"ap_{m}_{lv}m"] = v.get("ap")
        b10 = max([v["p50"] for v in res[c["id"]].get(10, {}).values() if v.get("p50") is not None], default=None)
        b40 = max([v["p50"] for v in res[c["id"]].get(40, {}).values() if v.get("p50") is not None], default=None)
        r["d_10m_minus_40m"] = round(b10 - b40, 4) if b10 is not None and b40 is not None else None
        r.update(extras(c))
        rows.append(r)
    if rows:
        fields = list(dict.fromkeys(k for r in rows for k in r))
        with (OUT / "atlas.csv").open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
    # method comparison: median headline over concepts, per level
    mrows = []
    for lv in LEVELS:
        for m in METHODS:
            vals = [res[c][lv][m]["p50"] for c in res if lv in res[c] and m in res[c][lv] and res[c][lv][m].get("p50") is not None]
            if vals:
                mrows.append([f"{lv} m", m, len(vals), round(float(np.median(vals)), 3), round(float(np.mean(vals)), 3)])
    wins = defaultdict(int)
    for r in rows:
        if r["best_method"]:
            wins[r["best_method"]] += 1
    # large-object experiment
    lo = [_json(p) for p in sorted((DATA / "results" / "lo").glob("*.json"))] if (DATA / "results" / "lo").exists() else []
    lo = [x for x in lo if x]
    var_rows, lo_plot = [], defaultdict(list)
    variants = sorted({v for x in lo for v in x["summary"]})
    for v in variants:
        vals = [x["summary"][v]["precision@50"]["mean"] for x in lo if v in x["summary"] and "precision@50" in x["summary"][v]]
        var_rows.append([v, len(vals), round(float(np.mean(vals)), 3) if vals else None])
        for x in lo:
            if v in x["summary"] and "precision@50" in x["summary"][v]:
                lo_plot[v].append((x["median_area_m2"] / 1e4, x["summary"][v]["precision@50"]["mean"]))
    plots = []
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        if mrows:
            fig, ax = plt.subplots(figsize=(9, 4))
            for i, lv in enumerate(LEVELS):
                ms = [r for r in mrows if r[0] == f"{lv} m"]
                ax.bar(np.arange(len(ms)) + i * 0.4, [r[3] for r in ms], width=0.4, label=f"{lv} m")
                ax.set_xticks(np.arange(len(ms)) + 0.2, [r[1] for r in ms])
            ax.set_ylabel("median headline precision over concepts")
            ax.legend()
            fig.tight_layout()
            fig.savefig(OUT / "methods.png", dpi=120)
            plt.close(fig)
            plots.append("methods.png")
        pts = [(r["median_area_m2"] / 1e4, r[f"p50_M5_{lv}m"], lv) for r in rows for lv in LEVELS
               if r["type"] == "object" and r["median_area_m2"] and r.get(f"p50_M5_{lv}m") is not None]
        if pts:
            fig, ax = plt.subplots(figsize=(8, 4.5))
            for lv, col in ((40, "tab:orange"), (10, "tab:blue")):
                p = [(a, v) for a, v, l in pts if l == lv]
                if p:
                    ax.scatter(*zip(*p, strict=True), s=10, alpha=0.6, color=col, label=f"M5 probe, {lv} m")
            ax.set_xscale("log")
            ax.set_xlabel("median OSM object area (ha, log)")
            ax.set_ylabel("precision@50 sites")
            ax.legend()
            fig.tight_layout()
            fig.savefig(OUT / "size.png", dpi=120)
            plt.close(fig)
            plots.append("size.png")
        if lo_plot:
            fig, ax = plt.subplots(figsize=(9, 4.5))
            for v, p in sorted(lo_plot.items()):
                p = sorted(p)
                if not p:
                    continue
                ax.plot(*zip(*p, strict=True), marker="o", ms=3, lw=1, label=v)
            ax.set_xscale("log")
            ax.set_xlabel("median object area of the concept (ha, log)")
            ax.set_ylabel("precision@50 (mean of 20 seeds)")
            ax.legend(fontsize=7, ncol=2)
            fig.tight_layout()
            fig.savefig(OUT / "large_objects.png", dpi=120)
            plt.close(fig)
            plots.append("large_objects.png")
    except ImportError:
        pass
    perf = _json(DATA / "perf" / "bench.json")
    perf_txt = ""
    if perf:
        prow = [[k, v.get("wall_s"), v.get("gmac_per_s_wall"), v.get("gb_per_s_int8"), v.get("gemm_s"), v.get("topk_s")]
                for k, v in perf.items() if isinstance(v, dict) and "wall_s" in v]
        brow = [[k, v.get("queries"), v.get("scan_s"), v.get("gmac_per_s_wall"), v.get("gb_per_s_int8")]
                for k, v in perf.get("before_study_passes", {}).items()]
        perf_txt = ("## Performance (P0.5)\n\nAfter (fast engine, 256 queries):\n\n"
                    + table(["pass", "wall s", "GMAC/s", "GB/s int8", "gemm thread-s", "top-k thread-s"], prow)
                    + "\n\nBefore (the study's bench40m.exact passes):\n\n" + table(["level", "queries", "scan s", "GMAC/s", "GB/s"], brow))
        erow = engine_rows()
        if erow:
            perf_txt += ("\n\nIn production (P2 batches, exact search on the TEST tiles at 10 m and all subset tiles at 40 m; median "
                         "per batch; engine v3 = process-parallel scan with pread blocks, from 2026-10-17 10:50 UTC):\n\n"
                         + table(["level", "engine", "batches", "queries", "search s", "GMAC/s"], erow))
    n_obj = sum(1 for r in rows if r["type"] == "object")
    summary = [f"- **Concepts evaluated:** {len(rows)} of {len(cs)} ({n_obj} objects, {len(rows) - n_obj} landcover).",
               f"- **Tiers** (best method and resolution; A >= 0.7, B 0.4-0.7, C < 0.4): A {len(tiers['A'])}, B {len(tiers['B'])}, "
               f"C {len(tiers['C'])}. Examples A: {', '.join(tiers['A'][:6]) or '-'}; B: {', '.join(tiers['B'][:6]) or '-'}; "
               f"C: {', '.join(tiers['C'][:6]) or '-'}."]
    if wins:
        top = sorted(wins.items(), key=lambda kv: -kv[1])
        summary.append("- **Winning method** (most concepts where it is best): " + ", ".join(f"{m} {n}" for m, n in top[:5]) + ".")
    d = [r["d_10m_minus_40m"] for r in rows if r["d_10m_minus_40m"] is not None]
    if d:
        summary.append(f"- **10 m vs 40 m** (best method each): 10 m better by >= 0.05 in {sum(x >= 0.05 for x in d)}, worse by >= 0.05 in "
                       f"{sum(x <= -0.05 for x in d)}, within 0.05 in {sum(abs(x) < 0.05 for x in d)} of {len(d)} concepts.")
    parts = [f"# Concept atlas\n\nPrefix `{BUCKET}/`. Updated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}. The AlphaEarth "
             "Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. Map data (c) OpenStreetMap "
             "contributors, ODbL. OSM-based precision is a lower bound (unmapped objects count as misses).",
             "## 1. Executive summary" + ("" if (DATA / "results" / "p7" / "change.json").exists() else " (partial until the atlas is complete)")
             + "\n\n" + "\n".join(summary),
             perf_txt,
             "## Method comparison (median over concepts)\n\n" + table(["level", "method", "concepts", "median", "mean"], mrows) if mrows else "",
             "## Large-object experiment\n\n" + table(["variant", "concepts", "mean precision@50"], var_rows) if var_rows else "",
             *later_sections(rows),
             atlasnotes.METHODS.strip(), atlasnotes.DEVIATIONS.strip(), atlasnotes.LIMITATIONS.strip(),
             "## Label sources\n\n" + "\n".join(f"- {k}: {v}" for k, v in cfile.get("sources", {}).items())
             + f"\n\nDropped concepts / sources: {len(cfile.get('dropped', {}))} (see labels/concepts.json).",
             "## Plots\n\n" + "\n".join(f"![{p}]({p})" for p in plots) if plots else "",
             f"## VM hours and cost\n\n~{vm_hours()} h in the cluster10m runs so far (~${vm_hours() * SPOT_USD_H:.0f} at "
             f"${SPOT_USD_H}/h spot [calc])."]
    (OUT / "ATLAS_REPORT.md").write_text("\n\n".join(p for p in parts if p) + "\n")
    if BUCKET:
        upload(OUT, "report")


if __name__ == "__main__":
    main()
