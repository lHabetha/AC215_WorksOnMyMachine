"""Animated GIF of the k-means index for the MS2 deck: fit (assign/update) and a query that scans the closest clusters.

A 2-D sketch with k = 6. The real index (docs/ms2/model.md, docs/ms2/search.md) is spherical k-means with
k = 65,536 over 64-d unit vectors; a query ranks the centroids by dot product and scans clusters in that order
until it has read max(0.4 % of the region's cells, 655,360). Here distance in the plane stands in for the dot
product and the budget is a toy share of the toy cells.

    conda run -n claude python kmeans_gif.py --font-dir <dir with IBMPlexSans-*.ttf, IBMPlexMono-*.ttf> --out kmeans.gif
"""

import argparse
import itertools
from collections.abc import Callable
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager
from matplotlib.patches import FancyBboxPatch, Polygon
from PIL import Image

# Slide colours sampled from the deck screenshot; cluster hues are the dataviz skill's dark categorical steps.
BG = "#1b2128"
GREEN = "#79f27d"
INK = "#ffffff"
INK2 = "#9aa3ad"
MUTED = "#5d6773"
POINT_GREY = "#56606b"
BLUE, YELLOW, MAGENTA, AQUA, VIOLET, RED = "#3987e5", "#c98500", "#d55181", "#199e70", "#9085e9", "#e66767"
HUES = [BLUE, YELLOW, MAGENTA, AQUA, VIOLET, RED]
# Pairs the palette validator flags as hard to tell apart; they must never be neighbouring clusters.
CLASH = {frozenset(p) for p in [(AQUA, MAGENTA), (RED, MAGENTA), (VIOLET, BLUE)]}

W, H = 16.0, 9.0  # data units = the 16:9 canvas
PX, PY = 1280, 720
FPS = 25
K = 6
TOP_N = 12


def px(n: float) -> float:
    """Font size in points for n pixels at dpi 100."""
    return n * 72 / 100


def ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def rgba(hex_: str, a: float = 1.0) -> np.ndarray:
    return np.array([*matplotlib.colors.to_rgb(hex_), a])


def make_points(rng: np.random.Generator) -> np.ndarray:
    blobs = [  # centre, covariance, count
        ((2.7, 4.6), [[0.9, 0.25], [0.25, 0.7]], 230),
        ((5.6, 2.1), [[0.8, -0.2], [-0.2, 0.35]], 190),
        ((7.4, 5.4), [[0.7, 0.0], [0.0, 0.55]], 210),
        ((10.4, 2.7), [[0.9, 0.3], [0.3, 0.6]], 250),
        ((12.6, 5.6), [[0.6, -0.15], [-0.15, 0.45]], 170),
        ((14.1, 2.1), [[0.35, 0.0], [0.0, 0.5]], 140),
    ]
    pts = [rng.multivariate_normal(c, cov, n) for c, cov, n in blobs]
    pts.append(np.column_stack([rng.uniform(1.0, 15.0, 120), rng.uniform(1.0, 7.0, 120)]))
    p = np.vstack(pts)
    return p[(p[:, 0] > 0.6) & (p[:, 0] < 15.4) & (p[:, 1] > 0.9) & (p[:, 1] < 7.2)]


def assign(p: np.ndarray, c: np.ndarray) -> np.ndarray:
    return np.argmin(((p[:, None, :] - c[None]) ** 2).sum(-1), axis=1)


def lloyd(p: np.ndarray, c0: np.ndarray) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Centroids before each iteration and the assignment made in it; stops when the assignment repeats."""
    cents, labels = [c0], []
    while True:
        lab = assign(p, cents[-1])
        if labels and np.array_equal(lab, labels[-1]):
            return cents, labels
        if len(np.unique(lab)) < K:
            return cents, []  # an empty cluster: reject this start
        labels.append(lab)
        cents.append(np.array([p[lab == j].mean(0) for j in range(K)]))


def fit(p: np.ndarray) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Random-point initialisation; keep a seed that takes several visible iterations and ends one centre per blob."""
    for seed in range(2000):
        r = np.random.default_rng(seed)
        c0 = p[r.choice(len(p), K, replace=False)]
        if c0[:, 0].max() - c0[:, 0].min() > 9:  # start clumped so the centres visibly travel
            continue
        cents, labels = lloyd(p, c0)
        final = cents[-1]
        if 6 <= len(labels) <= 10 and np.sort(final[:, 0]).min() > 1.5 and np.diff(np.sort(final[:, 0])).min() > 1.0:
            return cents, labels
    raise SystemExit("no suitable initialisation")


def voronoi_cells(c: np.ndarray) -> list[np.ndarray]:
    """Each centre's region, clipped to the canvas (Sutherland-Hodgman against the bisectors)."""
    cells = []
    for i in range(len(c)):
        poly = np.array([[0, 0], [W, 0], [W, H], [0, H]], float)
        for j in range(len(c)):
            if i == j or len(poly) == 0:
                continue
            n, m = c[j] - c[i], (c[i] + c[j]) / 2
            d = (poly - m) @ n
            out = []
            for a in range(len(poly)):
                b = (a + 1) % len(poly)
                if d[a] <= 0:
                    out.append(poly[a])
                if (d[a] <= 0) != (d[b] <= 0):
                    out.append(poly[a] + (poly[b] - poly[a]) * d[a] / (d[a] - d[b]))
            poly = np.array(out)
        cells.append(poly)
    return cells


def neighbours(c: np.ndarray) -> set[frozenset[int]]:
    gx, gy = np.meshgrid(np.linspace(0, W, 400), np.linspace(0, H, 225))
    g = np.column_stack([gx.ravel(), gy.ravel()])
    d = np.sqrt(((g[:, None, :] - c[None]) ** 2).sum(-1))
    o = np.argsort(d, 1)
    near = d[np.arange(len(g)), o[:, 1]] - d[np.arange(len(g)), o[:, 0]] < 0.05
    return {frozenset((int(a), int(b))) for a, b in o[near, :2]}


def colour_clusters(c: np.ndarray) -> list[str]:
    adj = neighbours(c)
    for perm in itertools.permutations(HUES):
        if all(frozenset((perm[a], perm[b])) not in CLASH for a, b in map(tuple, adj)):
            return list(perm)
    raise SystemExit("no clash-free colouring")


class Scene:
    """Everything one frame shows; segments copy and modify it."""

    def __init__(self, n: int) -> None:
        self.pt_rgba = np.tile(rgba(POINT_GREY, 0.9), (n, 1))
        self.cents = np.zeros((K, 2))
        self.cent_scale = np.zeros(K)
        self.trails: list[list[np.ndarray]] = [[] for _ in range(K)]
        self.trail_alpha = 0.0
        self.vor_alpha = np.zeros(K)
        self.eyebrow = ""
        self.header = ""
        self.text_alpha = 1.0
        self.query: np.ndarray | None = None
        self.query_alpha = 0.0
        self.rank_alpha = np.zeros(K)
        self.rank_green = np.zeros(K)
        self.bar: tuple[float, float, float] | None = None  # scanned share, budget share, alpha
        self.ring_idx = np.array([], int)
        self.ring_alpha = 0.0
        self.check_alpha = 0.0
        self.fade = 1.0

    def copy(self) -> "Scene":
        s = Scene.__new__(Scene)
        s.__dict__ = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in self.__dict__.items()}
        s.trails = [list(t) for t in self.trails]
        return s


def render(fig: plt.Figure, ax: plt.Axes, s: Scene, p: np.ndarray, colours: list[str], fonts: dict) -> Image.Image:
    ax.cla()
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")
    f = s.fade

    for i, poly in enumerate(voronoi_cells(s.cents) if s.vor_alpha.any() else []):
        if s.vor_alpha[i] > 0 and len(poly):
            ax.add_patch(Polygon(poly, closed=True, facecolor=rgba(colours[i], 0.10 * s.vor_alpha[i] * f),
                                 edgecolor=rgba("#c9d1d9", 0.22 * s.vor_alpha[i] * f), linewidth=1.2, zorder=1))

    pc = s.pt_rgba.copy()
    pc[:, 3] *= f
    ax.scatter(p[:, 0], p[:, 1], s=14, c=pc, linewidths=0, zorder=2)

    if s.ring_alpha > 0:
        r = p[s.ring_idx]
        ax.scatter(r[:, 0], r[:, 1], s=120, facecolors="none", edgecolors=[rgba(GREEN, s.ring_alpha * f)],
                   linewidths=2.0, zorder=6)

    if s.trail_alpha > 0:
        for i, t in enumerate(s.trails):
            if len(t) > 1:
                t = np.array(t)
                ax.plot(t[:, 0], t[:, 1], color=rgba(colours[i], 0.55 * s.trail_alpha * f), lw=2, zorder=3,
                        solid_capstyle="round")

    if s.query is not None:
        for i in range(K):
            a = s.rank_alpha[i] * f
            if a <= 0:
                continue
            col = GREEN if s.rank_green[i] > 0.5 else "#c9d1d9"
            ax.plot(*zip(s.query, s.cents[i]), color=rgba(col, 0.55 * a), lw=1.6, ls=(0, (4, 4)), zorder=4)

    for i in range(K):
        if s.cent_scale[i] > 0:
            ax.scatter(*s.cents[i], s=260 * s.cent_scale[i] ** 2, color=rgba(colours[i], f),
                       edgecolors=[rgba(INK, f)], linewidths=2.5, zorder=5)

    if s.query is not None:
        qa = s.query_alpha * f
        ax.scatter(*s.query, s=520, marker="*", color=rgba(GREEN, qa), edgecolors=[rgba(BG, qa)], linewidths=1.5,
                   zorder=7)
        d = np.linalg.norm(s.cents - s.query, axis=1)
        for rank, i in enumerate(np.argsort(d), 1):
            a = s.rank_alpha[i] * f
            if a > 0:
                v = s.cents[i] - s.query
                pos = s.cents[i] + 0.42 * v / np.linalg.norm(v)
                col = GREEN if s.rank_green[i] > 0.5 else INK
                ax.text(*pos, f"#{rank}", ha="center", va="center", color=rgba(col, a), fontsize=px(20),
                        fontproperties=fonts["mono_med"], zorder=8,
                        bbox=dict(boxstyle="round,pad=0.25", fc=rgba(BG, 0.85 * a), ec="none"))

    ta = s.text_alpha * f
    ax.text(0.45, 8.45, s.eyebrow, color=rgba(GREEN, ta), fontsize=px(17), fontproperties=fonts["mono_med"],
            va="center")
    ax.text(0.45, 7.85, s.header, color=rgba(INK, ta), fontsize=px(30), fontproperties=fonts["sans_med"],
            va="center")
    ax.text(W - 0.3, 0.32, "2-D sketch · real index: 64-D vectors, 65,536 clusters", ha="right", va="center",
            color=rgba(INK2, 0.8 * f), fontsize=px(15), fontproperties=fonts["mono"])

    if s.bar is not None:
        share, budget, a = s.bar
        a *= f
        x0, y0, bw, bh = 0.45, 0.55, 4.6, 0.16
        ax.add_patch(FancyBboxPatch((x0, y0), bw, bh, boxstyle="round,pad=0,rounding_size=0.06",
                                    fc=rgba("#2c343d", a), ec="none", zorder=9))
        if share > 0:
            ax.add_patch(FancyBboxPatch((x0, y0), bw * share, bh, boxstyle="round,pad=0,rounding_size=0.06",
                                        fc=rgba(GREEN, a), ec="none", zorder=10))
        bx = x0 + bw * budget
        ax.plot([bx, bx], [y0 - 0.12, y0 + bh + 0.12], color=rgba(INK, a), lw=2, zorder=11)
        ax.text(x0, y0 + bh + 0.32, f"cells scanned  {share * 100:4.0f} %", color=rgba(INK, a), fontsize=px(18),
                fontproperties=fonts["mono"], va="center")
        ax.text(bx, y0 - 0.33, f"budget {budget * 100:.0f} %", color=rgba(INK2, a), fontsize=px(15),
                fontproperties=fonts["mono"], va="center", ha="center")

    if s.check_alpha > 0:
        ax.text(W - 0.3, 0.85, f"✓ same top {TOP_N} as checking every cell", ha="right", va="center",
                color=rgba(GREEN, s.check_alpha * f), fontsize=px(20), fontproperties=fonts["sans_med"])

    fig.canvas.draw()
    return Image.fromarray(np.asarray(fig.canvas.buffer_rgba())[..., :3].copy())


def build(p: np.ndarray) -> tuple[list[tuple[Scene, int]], list[str]]:
    """The timeline as (scene, duration in ms) pairs."""
    cents, labels = fit(p)
    colours = colour_clusters(cents[-1])
    cl = np.array([rgba(c, 0.95) for c in colours])
    frames: list[tuple[Scene, int]] = []
    ms = 1000 // FPS

    def seg(s: Scene, seconds: float, fn: Callable[[Scene, float], None]) -> Scene:
        n = max(1, round(seconds * FPS))
        for k in range(n):
            t = (k + 1) / n
            x = s.copy()
            fn(x, t)
            frames.append((x, ms))
        out = s.copy()
        fn(out, 1.0)
        return out

    def hold(s: Scene, seconds: float) -> None:
        frames.append((s.copy(), int(seconds * 1000)))

    def text(s: Scene, eyebrow: str, header: str) -> Scene:
        def f(x: Scene, t: float) -> None:
            x.eyebrow, x.header, x.text_alpha = eyebrow, header, ease(t)

        return seg(s, 0.3, f)

    s = Scene(len(p))
    s.fade = 0.0
    s.eyebrow, s.header = "K-MEANS INDEX", "Every cell is a vector (one dot each)"
    s = seg(s, 0.6, lambda x, t: setattr(x, "fade", ease(t)))
    hold(s, 1.4)

    s.cents = cents[0].copy()
    s = text(s, "K-MEANS INDEX · START", f"Pick k = {K} starting centres at random")
    s = seg(s, 0.6, lambda x, t: setattr(x, "cent_scale", np.full(K, ease(t))))
    s.trails = [[c.copy()] for c in s.cents]
    s.trail_alpha = 1.0
    hold(s, 0.8)

    n_it = len(labels)
    for it in range(n_it):
        slow = it < 2
        old = s.pt_rgba.copy()
        new = cl[labels[it]]
        if slow:
            s = text(s, f"ITERATION {it + 1} · ASSIGN", "Each cell joins its nearest centre")
        else:
            s.eyebrow = f"ITERATION {it + 1} · ASSIGN"

        def assign_step(x: Scene, t: float, old: np.ndarray = old, new: np.ndarray = new, first: bool = it == 0) -> None:
            e = ease(t)
            x.pt_rgba = old * (1 - e) + new * e
            if first:
                x.vor_alpha = np.full(K, e)

        s = seg(s, 0.7 if slow else 0.35, assign_step)
        hold(s, 0.5 if slow else 0.15)

        c_from, c_to = s.cents.copy(), cents[it + 1]
        if slow:
            s = text(s, f"ITERATION {it + 1} · UPDATE", "Each centre moves to the mean of its cells")
        else:
            s.eyebrow, s.header = f"ITERATION {it + 1} · UPDATE", "Assign, update, repeat"

        def update_step(x: Scene, t: float, a: np.ndarray = c_from, b: np.ndarray = c_to) -> None:
            x.cents = a + (b - a) * ease(t)
            for i in range(K):
                x.trails[i] = x.trails[i] + [x.cents[i].copy()]

        s = seg(s, 0.9 if slow else 0.45, update_step)
        hold(s, 0.5 if slow else 0.15)

    s = text(s, "CONVERGED", "No cell changes cluster: the index is built")
    s = seg(s, 0.5, lambda x, t: setattr(x, "trail_alpha", 1 - ease(t)))
    hold(s, 1.6)

    # Query: inside one cluster, near the edge it shares with a neighbour, so the second-ranked cluster matters.
    adj = sorted(neighbours(s.cents), key=sorted)
    for pair in itertools.chain.from_iterable([(a, b), (b, a)] for a, b in map(sorted, adj)):
        a, b = pair
        q = s.cents[a] + 0.72 * ((s.cents[a] + s.cents[b]) / 2 - s.cents[a])
        order = np.argsort(np.linalg.norm(s.cents - q, axis=1))
        lab = labels[-1]
        sizes = np.array([(lab == j).sum() for j in order]) / len(p)
        exact = np.argsort(np.linalg.norm(p - q, axis=1))[:TOP_N]
        if order[0] != a or order[1] != b or colours[a] == AQUA:
            continue
        budget = np.ceil((sizes[0] + 0.05) * 20) / 20  # round up to 5 %, so the first cluster alone is short
        if not (sizes[0] < budget <= sizes[0] + sizes[1]):
            continue
        if set(lab[exact]) <= {a, b} and len(set(lab[exact])) == 2:
            break
    else:
        raise SystemExit("no query position where two clusters hold the exact top results")

    s.query = q
    s.bar = (0.0, float(budget), 0.0)
    s = text(s, "SEARCH", "A query vector arrives (e.g. averaged solar-farm seeds)")
    s = seg(s, 0.5, lambda x, t: setattr(x, "query_alpha", ease(t)))
    hold(s, 1.0)

    s = text(s, "SEARCH · RANK", f"Rank all {K} centres by similarity to the query")
    s = seg(s, 0.8, lambda x, t: setattr(x, "rank_alpha", np.full(K, ease(t))))
    hold(s, 1.2)

    s = text(s, "SEARCH · SCAN", "Scan clusters in rank order until the budget is met")
    base = s.pt_rgba.copy()
    dim = base.copy()
    dim[:, 3] = 0.13

    def bar_in(x: Scene, t: float) -> None:
        x.bar = (0.0, float(budget), ease(t))
        x.pt_rgba = base * (1 - ease(t)) + dim * ease(t)
        x.vor_alpha = np.full(K, 1 - 0.7 * ease(t))
        x.rank_alpha = np.full(K, 1 - 0.6 * ease(t))

    s = seg(s, 0.6, bar_in)
    hold(s, 0.3)
    done = 0.0
    for rank, j in enumerate(order[:2]):
        sel = lab == j

        def light(x: Scene, t: float, sel: np.ndarray = sel, j: int = j, start: float = done,
                  size: float = sizes[rank]) -> None:
            e = ease(t)
            x.pt_rgba[sel] = dim[sel] * (1 - e) + base[sel] * e
            x.vor_alpha[j] = 0.3 + 1.2 * e
            x.rank_alpha[j] = 0.4 + 0.6 * e
            x.rank_green[j] = 1.0
            x.bar = (start + size * e, float(budget), 1.0)

        s = seg(s, 0.9, light)
        done += sizes[rank]
        hold(s, 0.5)

    s.ring_idx = exact
    s = text(s, "SEARCH · RESULTS", f"Keep the best {TOP_N} cells, then merge them into sites")
    s = seg(s, 0.6, lambda x, t: setattr(x, "ring_alpha", ease(t)))
    s = seg(s, 0.5, lambda x, t: setattr(x, "check_alpha", ease(t)))
    hold(s, 3.0)

    seg(s, 0.7, lambda x, t: setattr(x, "fade", 1 - ease(t)))
    frames[-1] = (frames[-1][0], 300)
    return frames, colours


def save_gif(images: list[Image.Image], durations: list[int], out: Path) -> None:
    """One shared palette, no dithering (dither noise would flicker frame to frame)."""
    step = max(1, len(images) // 24)
    sample = images[::step]
    mosaic = Image.new("RGB", (PX, PY * len(sample)))
    for i, im in enumerate(sample):
        mosaic.paste(im, (0, PY * i))
    pal = mosaic.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    q = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in images]
    q[0].save(out, save_all=True, append_images=q[1:], duration=durations, loop=0, optimize=False, disposal=1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("kmeans.gif"))
    ap.add_argument("--font-dir", type=Path, help="folder with IBM Plex Sans/Mono .ttf files (else default sans)")
    ap.add_argument("--frames", type=Path, help="also write every frame as PNG here (for review)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    fonts = {}
    for key, name in [("sans_med", "IBMPlexSans-Medium"), ("mono", "IBMPlexMono-Regular"),
                      ("mono_med", "IBMPlexMono-Medium")]:
        path = args.font_dir / f"{name}.ttf" if args.font_dir else None
        fonts[key] = font_manager.FontProperties(fname=path) if path and path.exists() else font_manager.FontProperties()

    p = make_points(np.random.default_rng(args.seed))
    frames, colours = build(p)

    fig = plt.figure(figsize=(PX / 100, PY / 100), dpi=100, facecolor=BG)
    ax = fig.add_axes((0, 0, 1, 1), facecolor=BG)
    images = [render(fig, ax, sc, p, colours, fonts) for sc, _ in frames]
    if args.frames:
        args.frames.mkdir(parents=True, exist_ok=True)
        for i, im in enumerate(images):
            im.save(args.frames / f"{i:04d}.png")
    save_gif(images, [d for _, d in frames], args.out)
    total = sum(d for _, d in frames) / 1000
    print(f"{len(images)} frames, {total:.1f} s, {len(p)} points, {args.out} {args.out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
