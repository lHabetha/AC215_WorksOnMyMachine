"""RESULTS.md from the result files in results/ only: no number in it is typed by hand (SPEC, PLAN Task 13).

    python -m bench40m.results_md [--results results] [--queries seeds/seeds-v2-queries.json] > RESULTS.md

Sections appear when their files exist: machine fit, exact references (Phase C), PCA energy kept (Phase D), the
simulated quality table (report.py's phaseE-quality-*.md), the real first-pass + re-rank sweeps against the int8
brute-force baseline (Phase E), and the clustered first pass (Phase F). Latency of a two-stage search at (K, C) is
the first pass + rank -> cell mapping + cold re-rank of the C candidates, as in report.latency_points; recall is the
mean over a query group (headline: visually confirmed rare queries).
"""

import argparse
import json
from pathlib import Path

import numpy as np

from bench40m.report import _groups_of, two_stage_latency

HEAD_GROUPS = ("confirmed_rare", "confirmed_common")


def table(head: list[str], rows: list[list[object]]) -> str:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _mean(xs: list[float]) -> str:
    return f"{np.mean(xs):.3f}" if xs else "n/a"


def _ms(xs: list[float], q: float = 50) -> str:
    return f"{np.percentile(xs, q) * 1000:.0f}" if xs else "n/a"


def _in_group(queries: list[dict], group: str) -> set[str]:
    return {q["query_id"] for q in queries if group in _groups_of(q)}


def machine_section(fit: dict, fit_file: str) -> str:
    rows = []
    for st, sc in zip(fit["stream"], fit["scan"], strict=True):
        i8, i4 = sc["int8"], sc["pca32_int4"]
        rows.append(
            [
                st["threads"],
                st["read_GB_s"],
                st["triad_GB_s"],
                f"{i8['cells_per_s'] / 1e9:.2f}",
                i8["GB_s"],
                f"{i4['cells_per_s'] / 1e9:.2f}",
                i4["GB_s"],
            ]
        )
    return (
        f"## Machine fit ({fit_file})\n\n"
        + table(
            [
                "threads",
                "STREAM read GB/s",
                "triad GB/s",
                "int8 scan G cells/s",
                "int8 GB/s",
                "PCA-32 int4 G cells/s",
                "int4 GB/s",
            ],
            rows,
        )
        + f"\n\nAll {fit['load']['cells']:,} valid cells ({fit['load']['bytes']:,} B) loaded in {fit['load']['s']} s."
    )


def exact_section(runs: list[tuple[str, dict, dict]]) -> str:
    rows = [
        [
            f"`{s['run_id']}`",
            rec.get("machine", rec["host"]),
            f"l{rec['params']['level']}",
            rec["params"]["seeds"],
            len(s["queries"]),
            f"{s['n_valid']:,}",
            s["scan_s"],
            s["read_GB_s"],
            name,
        ]
        for name, s, rec in runs
    ]
    return "## Phase C: exact references\n\n" + table(
        ["run", "machine", "level", "seeds", "queries", "valid cells", "scan s", "GB/s", "file"], rows
    )


def phase_d_section(d: dict, name: str, ks: tuple[str, ...] = ("16", "24", "32")) -> str:
    rand = next(v for k, v in d.items() if k.startswith("random_"))
    rows = [
        ["US average (Σλ)", "", *(d["us_average"][k] for k in ks)],
        ["random valid cells (mean)", "", *(rand[k]["mean"] for k in ks)],
    ]
    for c in d["concepts"]:
        ok = c.get("seed_cells_visual_ok", {})
        src = ok if ok.get("n") else c["seed_cells"]
        rows.append([c["concept"], c["rarity"], *(src[k]["mean"] if k in src else "n/a" for k in ks)])
    return (
        f"## Phase D: squared norm kept by the first k PCA components ({name}, run `{d['run_id']}`)\n\n"
        "Mean over the visually confirmed seed cells of each concept (all seeds where none is confirmed).\n\n"
        + table(["concept", "rarity", *(f"k = {k}" for k in ks)], rows)
    )


def sweep_point(sw: dict, queries: list[dict], group: str, k: int, c: int) -> dict:
    """Median / p90 latency (s) and mean real recall@k at C = c over a group, from one bench40m.sweep result."""
    ids = _in_group(queries, group)
    lat, rec = [], []
    for r in sw["queries"]:
        pc = r["per_c"].get(str(c))
        if r["query_id"] not in ids or pc is None or str(k) not in pc["recall"]:
            continue
        lat.append(two_stage_latency(r, str(c)))
        rec.append(pc["recall"][str(k)])
    return {"lat": lat, "rec": rec}


def baseline_point(b: dict, queries: list[dict], group: str, k: int) -> dict:
    ids = _in_group(queries, group)
    rows = [r["per_k"][str(k)] for r in b["queries"] if r["query_id"] in ids]
    return {"lat": [r["s"] for r in rows], "rec": [r["recall"] for r in rows]}


def phase_e_section(sweeps: list[dict], baseline: dict | None, queries: list[dict]) -> str:
    runs = {x["exact_run"] for x in [*sweeps, *([baseline] if baseline else [])]}
    if len(runs) > 1:
        raise ValueError(f"Phase E results from different exact runs in one table: {sorted(runs)}")
    cells = ((100, 1_000), (1_000, 10_000))
    head = ["first pass", "RAM GB", "build s"]
    for k, c in cells:
        head += [f"K={k} C={c} median ms", "p90 ms", "recall rare", "recall common"]
    rows = []
    if baseline:
        b = baseline
        row = [
            f"int8 64-d brute force, {b['threads']} threads (`{b['run_id']}`)",
            f"{b['bytes_in_ram'] / 1e9:.0f}",
            b["load_s"],
        ]
        for k, _ in cells:
            r, c_ = (baseline_point(b, queries, g, k) for g in HEAD_GROUPS)
            row += [_ms(r["lat"] + c_["lat"]), _ms(r["lat"] + c_["lat"], 90), _mean(r["rec"]), _mean(c_["rec"])]
        rows.append(row)
    for sw in sweeps:
        row = [
            f"{sw['variant']['name']}, {sw['first_pass_threads']} threads (`{sw['run_id']}`)",
            f"{sw['code_bytes'] / 1e9:.1f}",
            sw["build_s"],
        ]
        for k, c in cells:
            r, c_ = (sweep_point(sw, queries, g, k, c) for g in HEAD_GROUPS)
            row += [_ms(r["lat"] + c_["lat"]), _ms(r["lat"] + c_["lat"], 90), _mean(r["rec"]), _mean(c_["rec"])]
        rows.append(row)
    return (
        "## Phase E: compressed first pass + exact re-rank vs brute force (real runs, RAM-resident)\n\n"
        "Latency over the confirmed queries (rare and common together); recall per group. The baseline needs no"
        " re-rank (C = K).\n\n" + table(head, rows)
    )


def phase_f_section(fsweeps: list[dict], queries: list[dict], k: int, c: int) -> str:
    """One row per (index, nprobe): latency (centroids + scan + lookup + mapping and cold re-rank of C candidates; the
    re-rank is timed at C = 1,000 / 10,000 / 100,000) and recall@K among the first C candidates."""
    rows = []
    for f in fsweeps:
        rare, common = (_in_group(queries, g) for g in HEAD_GROUPS)
        for s in f["sweep"]:
            lat, rr, rc = [], [], []
            for q in s["queries"]:
                rs = q["rerank_s"].get(str(c))
                rec = q["recall"].get(str(k), {}).get(str(c))
                if rs is None or rec is None:
                    continue
                if q["query_id"] in rare | common:
                    first = (
                        q["first_pass_s"][str(c)]
                        if "first_pass_s" in q
                        else q["centroid_s"] + q["scan_s"] + q["lookup_s"]
                    )
                    lat.append(first + q["map_s"][str(c)] + rs["cold"])
                (rr if q["query_id"] in rare else rc if q["query_id"] in common else []).append(rec)
            rows.append(
                [
                    f"k={f['k']} m={f['m']} {f['variant']['name']}, {f['scan_threads']} threads (`{f['run_id']}`)"
                    + ("" if "first_pass_s" in s["queries"][0] else " ‡"),
                    s["nprobe"],
                    f"{s['scanned_share'] * 100:.2f}",
                    _ms(lat),
                    _mean(rr),
                    _mean(rc),
                    f"{f['code_bytes'] / 1e9:.1f}",
                ]
            )
    return (
        f"## Phase F: clustered first pass (IVF) + exact re-rank, K = {k}, C = {c}\n\n"
        + table(["index", "nprobe", "% cells scanned", "median ms", "recall rare", "recall common", "RAM GB"], rows)
        + (
            "\n\n‡ first pass timed at C_max = 500,000 (top-c selection and order lookup of 500k candidates), not at"
            " C: an upper bound on the latency at this C."
            if any(r[0].endswith(" ‡") for r in rows)
            else ""
        )
    )


def showdown_section(report: str, dir_name: str) -> str:
    """The summary of a showdown report (bench40m.showdown_report), up to its per-query sections."""
    head = report.split("\n## ", 1)[0].split("\n", 1)[1].strip()
    return (
        f"## Showdown: airports and solar farms across the US (`{dir_name}`)\n\n{head}\n\nPer-query tables:"
        f" [{dir_name}/showdown-report.md]({dir_name}/showdown-report.md); top objects with map links and the M0"
        f" hits each method misses: [{dir_name}/showdown-report.html]({dir_name}/showdown-report.html)."
    )


def _load(p: Path) -> dict:
    return json.loads(p.read_text())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--results", type=Path, default=Path(__file__).resolve().parents[2] / "results")
    p.add_argument("--queries", type=Path, default=Path(__file__).resolve().parents[2] / "seeds/seeds-v2-queries.json")
    args = p.parse_args()
    r = args.results
    queries = _load(args.queries)["queries"]
    parts = [
        "# bench-40m results\n\nGenerated by `python -m bench40m.results_md` from the files in `results/`;"
        " every table names its run ids."
    ]
    fits = sorted(r.glob("phaseA-machinefit-*[0-9a-f].json"))
    if fits:
        parts.append(machine_section(_load(fits[-1]), fits[-1].name))
    exact = []
    for s in sorted(r.glob("phaseC-exact-*.json")):
        if s.name.endswith(".run.json"):
            continue
        rec = s.with_name(s.name.replace(".json", ".run.json"))
        exact.append((s.name, _load(s), _load(rec)))
    if exact:
        parts.append(exact_section(exact))
    ds = sorted(r.glob("phaseD-*[0-9a-f].json"))
    if ds:
        parts.append(phase_d_section(_load(ds[-1]), ds[-1].name))
    for qmd in sorted(r.glob("phaseE-quality-*.md")):
        parts.append("## Phase E: simulated recall (all 25 variants)\n\n" + qmd.read_text())
    sweeps = [_load(s) for s in sorted(r.glob("phaseE-sweep-*[0-9a-f].json"))]
    base = sorted(r.glob("phaseE-baseline-*[0-9a-f].json"))
    if sweeps or base:
        parts.append(phase_e_section(sweeps, _load(base[-1]) if base else None, queries))
    fs = [_load(s) for s in sorted(r.glob("phaseF-sweep-*[0-9a-f].json"))]
    if fs:
        parts += [phase_f_section(fs, queries, 100, 1_000), phase_f_section(fs, queries, 100, 10_000)]
    for rep in sorted(r.glob("showdown-*/showdown-report.md")):
        parts.append(showdown_section(rep.read_text(), f"{r.name}/{rep.parent.name}"))
    print("\n\n".join(parts) + "\n")


if __name__ == "__main__":
    main()
