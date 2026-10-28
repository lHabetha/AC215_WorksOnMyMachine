"""Chart and table of a multiyear_ne.keyframe result: storage kept vs search recall, per threshold and year.

    uv run python -m multiyear_ne.plot_keyframe results/keyframe-<run_id>.json

Writes <json stem>.png and <json stem>.md next to the JSON.
"""

import argparse
import json
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np

# dataviz reference palette: categorical slots 1-3 (blue, orange, aqua) for the three thresholds, text and grid inks
COLORS = ("#2a78d6", "#eb6834", "#1baf7a")
INK, INK2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"


def style(ax: mpl.axes.Axes, title: str) -> None:
    ax.set_title(title, loc="left", fontsize=11, color=INK, pad=8)
    ax.tick_params(labelsize=8.5, colors=INK2, length=0)
    ax.grid(axis="y", color=GRID, lw=0.8)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.set_facecolor(SURFACE)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("keyframe_json", type=Path)
    args = p.parse_args()
    d = json.loads(args.keyframe_json.read_text())
    years = sorted(d["years"], key=int)
    taus = [str(t) for t in d["taus"]]
    names = d["queries"]
    x = np.arange(len(years))

    plt.rcParams["font.family"] = ["Helvetica Neue", "Arial", "DejaVu Sans"]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.6), facecolor=SURFACE, gridspec_kw={"wspace": 0.28})
    for t, color in zip(taus, COLORS, strict=False):
        kept = [100 * d["years"][y]["kept"][t] for y in years]
        solar = [100 * d["years"][y]["queries"]["solar"][t]["recall"]["1000"] for y in years]
        others = np.array([[d["years"][y]["queries"][n][t]["recall"]["1000"] for n in names[1:]] for y in years])
        label = f"keep cells with cos < {float(t):.2f}"
        axes[0].plot(x, kept, color=color, lw=2, marker="o", ms=4, label=label)
        axes[1].plot(x, solar, color=color, lw=2, marker="o", ms=4)
        axes[2].plot(x, 100 * np.median(others, axis=1), color=color, lw=2, marker="o", ms=4)
        axes[2].fill_between(x, 100 * others.min(axis=1), 100 * others.max(axis=1), color=color, alpha=0.12, lw=0)
    style(axes[0], "Cells stored for the year (rest taken from 2025)")
    style(axes[1], "Solar query: recall of the exact top 1,000 cells")
    style(axes[2], f"{len(names) - 1} land-cover queries: recall@1,000 (median, range)")
    for ax in axes:
        ax.set_xticks(x, years)
        ax.yaxis.set_major_formatter(mpl.ticker.PercentFormatter(decimals=0))
    axes[0].set_ylim(0, 100)
    for ax in axes[1:]:
        ax.set_ylim(0, 100)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        frameon=False,
        fontsize=9,
        loc="upper left",
        ncol=3,
        bbox_to_anchor=(0.055, 1.045),
        labelcolor=INK2,
    )
    fig.suptitle(
        "Keyframe 2025 + changed cells only: storage vs search recall, New England 40 m",
        x=0.06,
        ha="left",
        fontsize=12.5,
        color=INK,
        y=1.12,
    )
    fig.text(
        0.06,
        -0.04,
        f"run {d['run_id']}. Recall = share of the exact search's top 1,000 cells that the "
        "keyframe version also puts in its top 1,000. The AlphaEarth Foundations Satellite Embedding dataset is "
        "produced by Google and Google DeepMind.",
        fontsize=8,
        color=INK2,
        ha="left",
    )
    png = args.keyframe_json.with_suffix(".png")
    fig.savefig(png, dpi=160, bbox_inches="tight", facecolor=SURFACE)

    lines = [
        "| year | tau | kept | solar R@100 | R@1k | R@10k | land-cover R@1k median (min) | score error top 1k |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for y in years:
        for t in taus:
            s = d["years"][y]["queries"]["solar"][t]
            o = [d["years"][y]["queries"][n][t]["recall"]["1000"] for n in names[1:]]
            err = np.mean([d["years"][y]["queries"][n][t]["score_err_top1000"] for n in names])
            lines.append(
                f"| {y} | {t} | {100 * d['years'][y]['kept'][t]:.1f} % | {s['recall']['100']:.2f} | "
                f"{s['recall']['1000']:.2f} | {s['recall']['10000']:.2f} | {np.median(o):.2f} ({min(o):.2f}) "
                f"| {err:.4f} |"
            )
    lines += [
        "",
        "Solar change check at USPVDB sites (AUC of s_B - s_A new vs stable; rule flags new / stable):",
        "",
        "| vectors | " + " | ".join(d["solar_change"]["exact"]) + " |",
        "|---|---|---|---|",
    ]
    for label, w in d["solar_change"].items():
        cells = [f"{v['auc_delta']:.3f} ({v['flagged_new']:.2f} / {v['flagged_stable']:.2f})" for v in w.values()]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    md = args.keyframe_json.with_suffix(".md")
    md.write_text(f"# Keyframe experiment, run {d['run_id']}\n\n" + "\n".join(lines) + "\n")
    print(png)
    print(md)


if __name__ == "__main__":
    main()
