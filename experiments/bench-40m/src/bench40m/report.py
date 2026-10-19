"""Phase E summary tables and plots from result files only (PLAN Task 13): RESULTS.md numbers are never typed in.

    python -m bench40m.report --sim results/phaseE-sim-RUN.json --queries seeds/seeds-v2-queries.json
                              [--sweeps results/phaseE-sweep-*.json] --out-dir results

Recall is averaged per query group: the headline is the visually confirmed RARE queries; confirmed common, and the
all-seeds groups follow (common concepts have flat score curves near the top, so their recall@K is fragile).
"""

import argparse
import json
from pathlib import Path

import numpy as np

GROUPS = ("confirmed_rare", "confirmed_common", "all_rare", "all_common")
# Categorical palette in fixed order (dataviz skill reference palette, light mode).
PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
INK, INK2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"


def _groups_of(q: dict) -> list[str]:
    return [f"{s}_{q['rarity']}" for s in q["sets"]]


def group_recall(recall: dict, queries: list[dict], k: str, y: str) -> dict:
    """{variant: {group: mean recall@K at C = y*K or None}}."""
    out = {}
    for v, per_q in recall.items():
        vals: dict[str, list[float]] = {g: [] for g in GROUPS}
        for q in queries:
            r = per_q.get(q["query_id"], {}).get(k, {}).get(y)
            if r is None:
                continue
            for g in _groups_of(q):
                vals[g].append(r)
        out[v] = {g: (round(float(np.mean(x)), 4) if x else None) for g, x in vals.items()}
    return out


def memory_gb(var: dict, n_valid: int) -> float:
    """Bytes of the codes for valid cells only, bit-packed (b = 5, 6 assume packing; float = 4 bytes per value)."""
    bits = 32 if var["bits"] is None else var["bits"]
    return round(n_valid * var["k"] * bits / 8 / 1e9, 2)


def _fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def quality_table(
    recall: dict, queries: list[dict], variants: list[dict], n_valid: int, cells: list[tuple[str, str]]
) -> str:
    """Markdown: one row per variant, one column per (K, y) and group."""
    head = ["variant", "GB"] + [f"{g} K={k} C={int(k) * int(y)}" for k, y in cells for g in GROUPS]
    rows = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    grouped = {cell: group_recall(recall, queries, *cell) for cell in cells}
    for var in variants:
        vals = [_fmt(grouped[cell][var["name"]][g]) for cell in cells for g in GROUPS]
        rows.append("| " + " | ".join([var["name"], f"{memory_gb(var, n_valid):.1f}", *vals]) + " |")
    return "\n".join(rows)


def _style(ax) -> None:  # noqa: ANN001 - matplotlib axes
    ax.set_facecolor(SURFACE)
    ax.grid(color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(INK2)
    ax.tick_params(colors=INK2)


def plot_recall_vs_c(recall: dict, queries: list[dict], names: list[str], path: Path, group: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ks, ys = ("100", "1000", "10000"), ("1", "2", "5", "10", "20", "50")
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.2), sharey=True)
    fig.patch.set_facecolor(SURFACE)
    for ax, k in zip(axes, ks, strict=True):
        for i, name in enumerate(names):
            pts = [(int(k) * int(y), group_recall({name: recall[name]}, queries, k, y)[name][group]) for y in ys]
            pts = [(c, r) for c, r in pts if r is not None]
            ax.plot(*zip(*pts, strict=True), color=PALETTE[i], lw=2, marker="o", ms=4, label=name)
        ax.set_xscale("log")
        ax.set_ylim(0, 1.02)
        ax.set_title(f"recall@{k}", loc="left", color=INK, fontsize=10)
        ax.set_xlabel("candidates re-ranked (C)", color=INK)
        _style(ax)
    axes[0].set_ylabel(f"mean recall, {group.replace('_', ' ')} queries", color=INK)
    axes[-1].legend(frameon=False, fontsize=8, loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=150, facecolor=SURFACE)
    plt.close(fig)


def two_stage_latency(row: dict, c: str) -> float:
    """Latency of one query of a bench40m.sweep result at C = c: the first pass timed at the nearest measured C at or
    above c (10,000 or C_max), mapping the C candidates to cells, and their cold re-rank."""
    first = row["first_pass_s"]["c10000"] if int(c) <= 10_000 else max(row["first_pass_s"].values())
    pc = row["per_c"][c]
    return first + pc["map_s"] + pc["cold"]["total_s"]


def latency_points(sweep: dict, queries: list[dict], group: str, k: str = "100") -> list[tuple[float, float]]:
    """(median latency in s (two_stage_latency), mean recall@k) per C over a group's queries."""
    ids = {q["query_id"] for q in queries if group in _groups_of(q)}
    rows = [r for r in sweep["queries"] if r["query_id"] in ids]
    out = []
    for c in sorted({c for r in rows for c in r["per_c"]}, key=int):
        lat, rec = [], []
        for r in rows:
            pc = r["per_c"].get(c)
            if pc is None or k not in pc["recall"]:
                continue
            lat.append(two_stage_latency(r, c))
            rec.append(pc["recall"][k])
        if rec:
            out.append((float(np.median(lat)), float(np.mean(rec))))
    return out


def plot_recall_vs_latency(sweeps: list[dict], queries: list[dict], path: Path, group: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(7, 4.5))
    fig.patch.set_facecolor(SURFACE)
    for i, sw in enumerate(sweeps):
        pts = latency_points(sw, queries, group)
        ax.plot(*zip(*pts, strict=True), color=PALETTE[i], lw=2, marker="o", ms=4, label=sw["variant"]["name"])
    ax.set_xscale("log")
    ax.set_ylim(0, 1.02)
    ax.set_xlabel("median latency per query, s (first pass + map + cold re-rank)", color=INK)
    ax.set_ylabel(f"mean recall@100, {group.replace('_', ' ')}", color=INK)
    _style(ax)
    ax.legend(frameon=False, fontsize=8, loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=150, facecolor=SURFACE)
    plt.close(fig)


def main() -> None:
    from bench40m.simulate import VARIANTS

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--sim", type=Path, required=True, help="recall.json of a bench40m.simulate run")
    p.add_argument("--queries", type=Path, required=True)
    p.add_argument("--sweeps", type=Path, nargs="*", default=[])
    p.add_argument("--out-dir", type=Path, required=True)
    args = p.parse_args()
    sim = json.loads(args.sim.read_text())
    queries = json.loads(args.queries.read_text())["queries"]
    cells = [("100", "10"), ("100", "50"), ("1000", "10"), ("10000", "10")]
    md = [
        f"Simulation run `{sim['run_id']}` (exact run `{sim['exact_run']}`, basis `{sim['basis_hash']}`), "
        f"{sim['n_valid']:,} valid cells. Recall = mean over the queries of each group.",
        "",
        quality_table(sim["recall"], queries, VARIANTS, sim["n_valid"], cells),
    ]
    (args.out_dir / f"phaseE-quality-{sim['run_id']}.md").write_text("\n".join(md) + "\n")
    shown = ["pca16-b4", "pca24-b4", "pca32-b4", "pca48-b4", "pca32-b8", "pca32-float", "raw64-b4", "sign64"]
    plot_recall_vs_c(sim["recall"], queries, shown, args.out_dir / "recall_vs_C.png", "confirmed_rare")
    plot_recall_vs_c(sim["recall"], queries, shown, args.out_dir / "recall_vs_C_common.png", "confirmed_common")
    if args.sweeps:
        sweeps = [json.loads(s.read_text()) for s in args.sweeps]
        plot_recall_vs_latency(sweeps, queries, args.out_dir / "recall_vs_latency.png", "confirmed_rare")
    print(md[0])


if __name__ == "__main__":
    main()
