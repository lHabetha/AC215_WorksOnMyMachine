"""Chart and table of a multiyear_ne.keyframe result: storage vs search quality as a function of the threshold.

    uv run python -m multiyear_ne.plot_keyframe results/keyframe-<run_id>.json [results/keyframe-<run_id>.json ...]

Four panels, threshold on the x axis (each a single measure, years and queries summarised as a line and a band):
storage for all nine years, solar recall@1,000, land-cover recall@1,000, and land-cover quality loss (how much lower
the keyframe's top 1,000 scores by exact score, as a share of the true top 1,000's score range). Writes
<json stem>.png and <json stem>.md next to the JSON. Several runs of the same score run and queries (different
--taus) are merged into one chart, written as <last json stem>-all.png and .md.
"""

import argparse
import json
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np

# dataviz reference palette: slot 1 (blue) for the single series, text and grid inks
BLUE, INK, INK2, GRID, SURFACE = "#2a78d6", "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"


def style(ax: mpl.axes.Axes, title: str, taus: list[float]) -> None:
    ax.set_title(title, loc="left", fontsize=10.5, color=INK, pad=8)
    ax.set_xticks(taus, [f"{t:.2f}" for t in taus], fontsize=8)
    ax.set_xlabel("keep a cell when cos to 2025 is below", fontsize=8.5, color=INK2)
    ax.yaxis.set_major_formatter(mpl.ticker.PercentFormatter(decimals=0))
    ax.set_ylim(0, 100)
    ax.tick_params(labelsize=8.5, colors=INK2, length=0)
    ax.grid(axis="y", color=GRID, lw=0.8)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.set_facecolor(SURFACE)


def band(ax: mpl.axes.Axes, x: list[float], mid: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> None:
    ax.fill_between(x, lo, hi, color=BLUE, alpha=0.15, lw=0)
    ax.plot(x, mid, color=BLUE, lw=2, marker="o", ms=4)


def merge(runs: list[dict]) -> dict:
    """One result with the thresholds of all runs (same score run, queries and years; the first run wins a tie)."""
    d = runs[0]
    for r in runs[1:]:
        if (r["score_run"], r["queries"], sorted(r["years"])) != (d["score_run"], d["queries"], sorted(d["years"])):
            raise SystemExit(f"run {r['run_id']} has another score run, query set or years than {d['run_id']}")
        for y, yr in r["years"].items():
            d["years"][y]["kept"] = {**yr["kept"], **d["years"][y]["kept"]}
            for n, per in yr["queries"].items():
                d["years"][y]["queries"][n] = {**per, **d["years"][y]["queries"][n]}
        d["solar_change"] = {**r["solar_change"], **d["solar_change"]}
        d["taus"] = sorted(set(d["taus"]) | set(r["taus"]))
        d["run_id"] += f" + {r['run_id']}"
    # solar_change in threshold order, exact first
    d["solar_change"] = {"exact": d["solar_change"]["exact"], **{str(t): d["solar_change"][str(t)] for t in d["taus"]}}
    return d


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("keyframe_json", type=Path, nargs="+")
    args = p.parse_args()
    d = merge([json.loads(f.read_text()) for f in args.keyframe_json])
    last = args.keyframe_json[-1]
    stem = last.with_name(last.stem + "-all") if len(args.keyframe_json) > 1 else last
    years = sorted(d["years"], key=int)
    taus = [float(t) for t in d["taus"]]
    ts = [str(t) for t in d["taus"]]
    others = d["queries"][1:]
    q = {y: d["years"][y]["queries"] for y in years}

    stored = np.array([100 * (1 + sum(d["years"][y]["kept"][t] for y in years)) / (len(years) + 1) for t in ts])
    solar = np.array([[100 * q[y]["solar"][t]["recall"]["1000"] for y in years] for t in ts])  # [tau, year]
    lc = np.array([[100 * q[y][n][t]["recall"]["1000"] for y in years for n in others] for t in ts])
    has_gap = "exact_gap_top1000" in q[years[0]]["solar"][ts[0]]
    if has_gap:
        loss = np.array(
            [
                [
                    100 * q[y][n][t]["exact_gap_top1000"] / max(q[y][n][t]["exact_range_top1000"], 1e-9)
                    for y in years
                    for n in others
                ]
                for t in ts
            ]
        )

    plt.rcParams["font.family"] = ["Helvetica Neue", "Arial", "DejaVu Sans"]
    n_panels = 4 if has_gap else 3
    fig, axes = plt.subplots(1, n_panels, figsize=(5 * n_panels, 4.4), facecolor=SURFACE, gridspec_kw={"wspace": 0.3})
    axes[0].plot(taus, stored, color=BLUE, lw=2, marker="o", ms=4)
    for x, v in zip(taus, stored, strict=True):
        axes[0].annotate(
            f"{v:.0f}%", (x, v), xytext=(0, 7), textcoords="offset points", ha="center", fontsize=8, color=INK2
        )
    style(axes[0], "Stored, all nine years (vs keeping every year)", taus)
    band(axes[1], taus, solar.mean(axis=1), solar.min(axis=1), solar.max(axis=1))
    style(axes[1], "Solar query: recall@1,000 (mean, range over years)", taus)
    band(axes[2], taus, np.median(lc, axis=1), np.percentile(lc, 10, axis=1), np.percentile(lc, 90, axis=1))
    style(axes[2], f"{len(others)} land-cover queries: recall@1,000 (median, p10-p90)", taus)
    if has_gap:
        band(axes[3], taus, np.median(loss, axis=1), np.percentile(loss, 10, axis=1), np.percentile(loss, 90, axis=1))
        style(axes[3], "Land cover: quality loss of the top 1,000 (median, p10-p90)", taus)
        axes[3].set_ylim(0, max(10, float(np.percentile(loss, 90, axis=1).max()) * 1.15))
    fig.suptitle(
        "Keyframe 2025 + changed cells only: storage vs search quality, New England 40 m, 2017-2024",
        x=0.06,
        ha="left",
        fontsize=12.5,
        color=INK,
        y=1.04,
    )
    fig.text(
        0.06,
        -0.06,
        f"run {d['run_id']}. Recall = share of the exact search's top 1,000 cells also in the "
        "keyframe version's top 1,000. Quality loss = drop in mean exact score of the top 1,000, as a share of the "
        "exact top 1,000's score range. The AlphaEarth Foundations Satellite Embedding dataset is produced by "
        "Google and Google DeepMind.",
        fontsize=7.5,
        color=INK2,
        ha="left",
        wrap=True,
    )
    png = stem.with_suffix(".png")
    fig.savefig(png, dpi=160, bbox_inches="tight", facecolor=SURFACE)

    head = (
        "| tau | stored (9 years) | solar R@1k mean (min) | land-cover R@1k median | land-cover quality loss median |"
    )
    lines = [head, "|---|---|---|---|---|"]
    for k, t in enumerate(ts):
        gap = f"{np.median(loss[k]):.1f} %" if has_gap else "—"
        lines.append(
            f"| {t} | {stored[k]:.0f} % | {solar[k].mean():.0f} % ({solar[k].min():.0f} %) | "
            f"{np.median(lc[k]):.0f} % | {gap} |"
        )
    lines += [
        "",
        "Per year, solar recall@1,000:",
        "",
        "| tau | " + " | ".join(years) + " |",
        "|---|" + "---|" * len(years),
    ]
    lines += [f"| {t} | " + " | ".join(f"{v:.2f}" for v in solar[k] / 100) + " |" for k, t in enumerate(ts)]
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
    md = stem.with_suffix(".md")
    md.write_text(f"# Keyframe experiment, run {d['run_id']}\n\n" + "\n".join(lines) + "\n")
    print(png)
    print(md)


if __name__ == "__main__":
    main()
