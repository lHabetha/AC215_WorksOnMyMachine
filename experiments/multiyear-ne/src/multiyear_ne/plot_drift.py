"""Chart and table of year-to-year drift from a multiyear_ne.drift result (runs anywhere; needs only the JSON).

    uv run python -m multiyear_ne.plot_drift results/drift-<run_id>.json

"Unchanged" has no natural cut: AEF re-derives every year's vector from that year's imagery, so even a parking lot
moves a little. The chart shows the share of cells at or above several cosine thresholds; the table adds the
percentiles. Writes <json stem>.png and <json stem>.md next to the JSON.
"""

import argparse
import json
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np

from multiyear_ne.layers import NE

THRESHOLDS = (0.99, 0.98, 0.95, 0.90)
# dataviz reference palette: blue ramp steps 650 / 500 / 350 / 250 (ordinal: darker = stricter), text and grid inks
RAMP = ("#104281", "#256abf", "#5598e7", "#86b6ef")
INK, INK2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"


def hist_of(entry: dict) -> np.ndarray:
    return np.asarray(entry["hist"], dtype=np.int64)


def share_at_least(hist: np.ndarray, lo: float, hi: float, t: float) -> float:
    width = (hi - lo) / len(hist)
    i = round((t - lo) / width)
    return float(hist[i:].sum() / hist.sum())


def combine(regions: dict, names: tuple[str, ...], kind: str) -> dict[str, np.ndarray]:
    pairs = regions[names[0]][kind].keys()
    return {p: sum(hist_of(regions[r][kind][p]) for r in names) for p in pairs}


def panel(ax: mpl.axes.Axes, hists: dict[str, np.ndarray], lo: float, hi: float, labels: list[str], title: str) -> None:
    x = np.arange(len(labels))
    for t, color in zip(THRESHOLDS, RAMP, strict=True):
        y = [100 * share_at_least(h, lo, hi, t) for h in hists.values()]
        ax.plot(x, y, color=color, lw=2, marker="o", ms=4, label=f"cos ≥ {t:.2f}")
        ax.annotate(
            f"≥ {t:.2f}",
            (x[-1], y[-1]),
            xytext=(6, 0),
            textcoords="offset points",
            va="center",
            fontsize=8.5,
            color=INK2,
        )
    ax.set_title(title, loc="left", fontsize=11, color=INK, pad=8)
    ax.set_xticks(x, labels, fontsize=8.5, color=INK2)
    ax.set_ylim(0, 100)
    ax.set_xlim(-0.3, len(labels) - 0.3)
    ax.yaxis.set_major_formatter(mpl.ticker.PercentFormatter(decimals=0))
    ax.tick_params(axis="y", labelsize=8.5, colors=INK2, length=0)
    ax.tick_params(axis="x", length=0)
    ax.grid(axis="y", color=GRID, lw=0.8)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.set_facecolor(SURFACE)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("drift_json", type=Path)
    args = p.parse_args()
    d = json.loads(args.drift_json.read_text())
    lo, hi, _ = d["edges"]
    regions = d["regions"]
    ne = tuple(r for r in NE if r in regions)

    cons_ne, cons_nl = combine(regions, ne, "consecutive"), combine(regions, ("NL",), "consecutive")
    vs_ne = combine(regions, ne, "vs_last")
    cons_labels = [k.split("-")[1] for k in cons_ne]  # 2018 = 2017 -> 2018
    vs_labels = [k.split("-")[0] for k in vs_ne]

    plt.rcParams["font.family"] = ["Helvetica Neue", "Arial", "DejaVu Sans"]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.6), facecolor=SURFACE, gridspec_kw={"wspace": 0.28})
    panel(axes[0], cons_ne, lo, hi, cons_labels, "New England, one year to the next")
    panel(axes[1], cons_nl, lo, hi, cons_labels, "Netherlands, one year to the next")
    panel(axes[2], vs_ne, lo, hi, vs_labels, "New England, each year vs 2025")
    axes[0].set_ylabel("cells with cosine at or above the line", fontsize=9, color=INK2)
    for ax, xl in zip(axes, ("vs the year before", "vs the year before", "vs 2025"), strict=True):
        ax.set_xlabel(xl, fontsize=8.5, color=INK2)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        frameon=False,
        fontsize=9,
        loc="upper left",
        ncol=4,
        bbox_to_anchor=(0.055, 1.045),
        labelcolor=INK2,
    )
    fig.suptitle(
        "How much a 40 m cell's AlphaEarth vector changes between years (share of cells by cosine similarity)",
        x=0.06,
        ha="left",
        fontsize=12.5,
        color=INK,
        y=1.12,
    )
    fig.text(
        0.06,
        -0.06,
        f"run {d['run_id']}. New England = ME, NH, VT, MA, RI, CT, 107.3 M cells; Netherlands 26.0 M cells. Same cells "
        "every year, joined by cell id. The AlphaEarth Foundations Satellite Embedding dataset is produced by Google "
        "and Google DeepMind.",
        fontsize=8,
        color=INK2,
        ha="left",
    )
    png = args.drift_json.with_suffix(".png")
    fig.savefig(png, dpi=160, bbox_inches="tight", facecolor=SURFACE)

    rows = [
        "| region | pair | cells | ≥ 0.99 | ≥ 0.98 | ≥ 0.95 | ≥ 0.90 | p5 | p50 | identical int8 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name in (*ne, "NL"):
        for kind in ("consecutive", "vs_last"):
            for pair, e in regions[name][kind].items():
                h = hist_of(e)
                shares = " | ".join(f"{100 * share_at_least(h, lo, hi, t):.1f} %" for t in THRESHOLDS)
                rows.append(
                    f"| {name} | {pair} | {e['n']:,} | {shares} | {e['pct']['5']:.3f} | {e['pct']['50']:.3f} "
                    f"| {100 * e['identical'] / e['n']:.2f} % |"
                )
    for label, hs in (("New England", cons_ne), ("Netherlands", cons_nl), ("New England vs 2025", vs_ne)):
        for pair, h in hs.items():
            shares = " | ".join(f"{100 * share_at_least(h, lo, hi, t):.1f} %" for t in THRESHOLDS)
            rows.append(f"| **{label}** | {pair} | {int(h.sum()):,} | {shares} | | | |")
    md = args.drift_json.with_suffix(".md")
    md.write_text(f"# Year-to-year drift, run {d['run_id']}\n\n" + "\n".join(rows) + "\n")
    print(png)
    print(md)


if __name__ == "__main__":
    main()
