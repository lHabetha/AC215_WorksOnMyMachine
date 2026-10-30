"""Anchored logistic regression for refine rounds (P35; 01-final-proposal "LR: the first version").

Pure numpy/scipy, no service: the search service's LR endpoint reads the training cells on the search box, calls
`fit_lr`, scans with `LrModel.direction` and drops the model; only the 65-number direction and `LrInfo` are kept.

Training set (one row per cell, 64 numbers at the search's resolution):
- accepted example: an outline gives up to LR_EXAMPLE_CELLS cells closest to its own average, a point its one cell;
  yes, weight 1 per example split over its cells.
- checked place: its best <= MAX_BEST_CELLS cells; class = sign of the check score, weight = |score| per place split
  over its cells (sure 1, likely 0.5); unsure (0) left out. A user's mark counts USER_MARK_WEIGHT times.
- background: random scope cells (the same set every round, chosen by the caller), minus any within
  LR_BACKGROUND_EXCLUDE_M of a yes cell; weak no, together as much weight as all yes places.

Model: z = w.x + gamma*(m.x) + b, m = the initial direction. Only w is penalised (||w||^2 / 2C), so with few labels
the fit stays near m and moves away as labels add up. C is chosen by place-grouped cross-validation once there are
CV_MIN_PLACES yes and no places, a fixed default before that. A Platt calibration maps z to a chance that Haiku says
yes; code uses it to pick what to check, it is never shown as a percentage.
"""

import time
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from scipy.optimize import minimize
from scipy.spatial import KDTree
from scipy.special import expit, log_expit
from scipy.stats import rankdata
from threadpoolctl import threadpool_limits

from earthgrep.agent_schemas import (
    EMBED_DIM,
    LR_BACKGROUND_EXCLUDE_M,
    LR_EXAMPLE_CELLS,
    MAX_BEST_CELLS,
    MIN_EXAMPLES,
    THIN_NEGATIVES,
    LrInfo,
)
from earthgrep.runlog import get_logger

log = get_logger("lr")

USER_MARK_WEIGHT = 2.0  # 03-long-version: user marks count double [E2 may change]
DEFAULT_C = 1.0  # penalty on w before cross-validation can choose one [E2]
C_GRID = (0.1, 1.0, 10.0, 100.0)  # tried in this order, warm-started; stops once the held-out loss rises twice
FREE_RIDGE = 1e-6  # numerical only: keeps gamma and b finite when the labels separate perfectly
CV_MIN_PLACES = 10  # cross-validate once there are this many yes places and this many no places
CV_FOLDS = 3
CV_BACKGROUND = 4_000  # background cells the cross-validation fits use (reweighted); the final fit uses all
CV_MAXITER = 60  # solver iterations per cross-validation fit
FINAL_MAXITER = 200  # ... and for the final fit
FIT_CV_BUDGET_S = 1.0  # no new C is tried after this ...
CV_FIT_GRACE_S = 0.5  # a cross-validation fit running past the budget stops this much later
FIT_HARD_S = 3.0  # ... and the final fit stops here, whatever its state (live box: a C=100 fit once took 153 s)
EARTH_RADIUS_M = 6_371_000.0


class LrError(ValueError):
    """The training set cannot give a model (G3: too few positives)."""


@dataclass(frozen=True)
class TrainPlace:
    """One labelled place: its training cells (rows of 64 numbers), their lon/lat, and its score in [-1, 1]."""

    cells: np.ndarray  # (n, 64)
    score: float  # +1 accepted example; a check score otherwise
    lonlat: np.ndarray | None = None  # (n, 2), for the background exclusion; None skips it
    kind: Literal["example", "checked"] = "checked"
    user: bool = False  # the user's own mark
    place_id: str | None = None


def _rows(a: np.ndarray | None, idx: np.ndarray) -> np.ndarray | None:
    return None if a is None else np.asarray(a, dtype=np.float64).reshape(-1, 2)[idx]


def example_place(
    cells: np.ndarray, lonlat: np.ndarray | None = None, place_id: str | None = None, k: int = LR_EXAMPLE_CELLS
) -> TrainPlace:
    """An accepted example: up to k of its cells closest to its own average (a point is one cell)."""
    x = np.asarray(cells, dtype=np.float32).reshape(-1, EMBED_DIM)
    if len(x) == 0:
        raise ValueError("an example needs at least one cell")
    keep = np.argsort(-(x @ x.mean(axis=0)), kind="stable")[:k]
    return TrainPlace(x[keep], 1.0, _rows(lonlat, keep), "example", False, place_id)


def checked_place(
    cells: np.ndarray,
    score: float,
    lonlat: np.ndarray | None = None,
    user: bool = False,
    place_id: str | None = None,
) -> TrainPlace:
    """A checked result place: its best cells, best first (the search service's order); at most MAX_BEST_CELLS."""
    x = np.asarray(cells, dtype=np.float32).reshape(-1, EMBED_DIM)[:MAX_BEST_CELLS]
    keep = np.arange(len(x))
    return TrainPlace(x, float(np.clip(score, -1.0, 1.0)), _rows(lonlat, keep), "checked", user, place_id)


@dataclass
class TrainingSet:
    x: np.ndarray  # (N, 64) float64
    y: np.ndarray  # (N,) 1 yes / 0 no
    s: np.ndarray  # (N,) sample weights; each place sums to its weight
    group: np.ndarray  # (N,) place index; -1 for background cells
    place_y: np.ndarray  # (P,) class of each kept place
    positives: int  # yes places (examples + checked)
    negatives: int  # checked no places
    background: int  # background cells kept
    background_dropped: int
    thin_negatives: bool
    warnings: list[str] = field(default_factory=list)


def _xyz(lonlat: np.ndarray) -> np.ndarray:
    lon, lat = np.radians(lonlat[:, 0]), np.radians(lonlat[:, 1])
    return np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])


def build_training_set(
    places: list[TrainPlace],
    background: np.ndarray,
    background_lonlat: np.ndarray,
    exclude_m: float = LR_BACKGROUND_EXCLUDE_M,
    background_weight: float | None = None,
) -> TrainingSet:
    """background_weight: total weight of the background cells; None = the total weight of the yes places."""
    xs, ys, ss, gs, place_y, yes_ll = [], [], [], [], [], []
    pos = neg = 0
    for p in places:
        if p.score == 0 or len(p.cells) == 0:
            continue  # unsure: left out
        yes = p.score > 0
        weight = abs(p.score) * (USER_MARK_WEIGHT if p.user else 1.0)
        n = len(p.cells)
        gid = len(place_y)
        xs.append(np.asarray(p.cells, dtype=np.float64))
        ys.append(np.full(n, 1.0 if yes else 0.0))
        ss.append(np.full(n, weight / n))
        gs.append(np.full(n, gid))
        place_y.append(1.0 if yes else 0.0)
        pos += yes
        neg += not yes
        if yes and p.lonlat is not None:
            yes_ll.append(np.asarray(p.lonlat, dtype=np.float64).reshape(-1, 2))
    if pos < MIN_EXAMPLES:
        raise LrError(f"refine needs at least {MIN_EXAMPLES} yes places, has {pos}")

    bx = np.asarray(background, dtype=np.float64).reshape(-1, EMBED_DIM)
    bll = np.asarray(background_lonlat, dtype=np.float64).reshape(-1, 2)
    if len(bx) != len(bll):
        raise ValueError("background cells and background_lonlat differ in length")
    keep = np.ones(len(bx), dtype=bool)
    if yes_ll and len(bx):
        chord = 2 * np.sin(exclude_m / EARTH_RADIUS_M / 2)
        dist, _ = KDTree(_xyz(np.concatenate(yes_ll))).query(_xyz(bll), k=1, distance_upper_bound=chord)
        keep = ~np.isfinite(dist)
    bx = bx[keep]
    yes_weight = float(sum(s.sum() for s, y in zip(ss, ys, strict=True) if y[0] == 1.0))
    if len(bx):
        xs.append(bx)
        ys.append(np.zeros(len(bx)))
        total = yes_weight if background_weight is None else background_weight
        ss.append(np.full(len(bx), total / len(bx)))
        gs.append(np.full(len(bx), -1))

    warnings = []
    thin = neg < THIN_NEGATIVES
    if thin:
        warnings.append(f"only {neg} checked no places (< {THIN_NEGATIVES}): the model leans on background cells")
    if len(bx) == 0:
        warnings.append("no background cells left after the exclusion")
    return TrainingSet(
        x=np.concatenate(xs),
        y=np.concatenate(ys),
        s=np.concatenate(ss),
        group=np.concatenate(gs).astype(np.int64),
        place_y=np.asarray(place_y),
        positives=pos,
        negatives=neg,
        background=len(bx),
        background_dropped=int((~keep).sum()),
        thin_negatives=thin,
        warnings=warnings,
    )


class _Design:
    """The fit's columns, centred so the solver converges in few steps: [x - mu, (x - mu).m / sd, 1]. Centring only
    moves the intercept and the m column is rescaled by its free gamma, so w, its penalty and the optimum are the same
    as for [x, x.m, 1]; `unpack` maps a solution back to (w, gamma, b)."""

    def __init__(self, x: np.ndarray, s: np.ndarray, m: np.ndarray) -> None:
        self.m = m
        self.mu = (s @ x) / s.sum()
        xc = x - self.mu
        mx = xc @ m
        self.sd = float(np.sqrt((s @ mx**2) / s.sum())) or 1.0
        self.a = np.column_stack([xc, mx / self.sd, np.ones(len(x))])

    def unpack(self, th: np.ndarray) -> tuple[np.ndarray, float, float]:
        w, gamma = th[:EMBED_DIM], float(th[EMBED_DIM]) / self.sd
        return w, gamma, float(th[EMBED_DIM + 1] - (w + gamma * self.m) @ self.mu)


# gamma >= 0 (its design column is the m column over sd > 0, so the sign is the same): without background cells E2 saw
# fits with gamma -11.6 (golf), -48 (solar), -113 (runways), which turn the initial ranking upside down. w and b free.
_BOUNDS = [(None, None)] * EMBED_DIM + [(0.0, None), (None, None)]


class _Deadline(Exception):
    pass


@dataclass
class _Best:
    """The best point the solver evaluated so far (returned when the deadline stops it)."""

    theta: np.ndarray | None = None
    loss: float = np.inf
    n: int = 0


def _fit(
    a: np.ndarray,
    y: np.ndarray,
    s: np.ndarray,
    c: float,
    theta0: np.ndarray | None = None,
    maxiter: int = FINAL_MAXITER,
    deadline: float | None = None,
) -> tuple[np.ndarray, int]:
    """Weighted logistic loss + ||w||^2/(2c) on design rows a; gamma and b are free (bar FREE_RIDGE). Returns
    theta = (w, gamma', b') in the design's terms and the iterations used. theta0 warm-starts it; at most maxiter
    iterations, and it stops with the best point so far at `deadline` (perf_counter seconds)."""
    sign = 2 * y - 1
    d = EMBED_DIM
    best = _Best()

    def f(theta: np.ndarray) -> tuple[float, np.ndarray]:
        z = sign * (a @ theta)
        loss = (
            -float(s @ log_expit(z))
            + float(theta[:d] @ theta[:d]) / (2 * c)
            + FREE_RIDGE * float(theta[d:] @ theta[d:])
        )
        if loss < best.loss:
            best.theta, best.loss = theta.copy(), loss
        grad = -a.T @ (s * sign * expit(-z))
        grad[:d] += theta[:d] / c
        grad[d:] += 2 * FREE_RIDGE * theta[d:]
        return loss, grad

    def stop(_: np.ndarray) -> None:
        best.n += 1
        if deadline is not None and time.perf_counter() > deadline:
            raise _Deadline

    if theta0 is None:
        theta0 = np.zeros(d + 2)
        theta0[d] = 1.0
    theta0 = theta0.copy()
    theta0[d] = max(theta0[d], 0.0)
    try:
        res = minimize(
            f, theta0, jac=True, method="L-BFGS-B", callback=stop, bounds=_BOUNDS, options={"maxiter": maxiter}
        )
        return res.x, int(res.nit)
    except _Deadline:
        return (best.theta if best.theta is not None else theta0), best.n


def _auc(scores: np.ndarray, labels: np.ndarray) -> float | None:
    npos, nneg = int(labels.sum()), int((1 - labels).sum())
    if npos == 0 or nneg == 0:
        return None
    r = rankdata(scores)
    return float((r[labels == 1].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def _place_scores(z: np.ndarray, group: np.ndarray, places: np.ndarray) -> np.ndarray:
    return np.array([z[group == g].mean() for g in places])


def _cross_validate(
    ts: TrainingSet, des: _Design, seed: int, deadline: float
) -> tuple[float, float | None, np.ndarray, np.ndarray, list[np.ndarray]]:
    """Place-grouped k-fold over C_GRID (ascending, warm-started), on the labelled cells plus CV_BACKGROUND of the
    background cells. C is picked by held-out weighted log loss (place AUC saturates fast). Stops early when the loss
    rose twice in a row or at `deadline` (keeping the best C so far). Returns the best C, its held-out place AUC, the
    rows used, their out-of-fold scores and the best C's fold solutions (to warm-start the final fit)."""
    rng = np.random.default_rng(seed)
    bg = np.flatnonzero(ts.group < 0)
    keep_bg = rng.choice(bg, CV_BACKGROUND, replace=False) if len(bg) > CV_BACKGROUND else bg
    rows = np.concatenate([np.flatnonzero(ts.group >= 0), np.sort(keep_bg)])
    a, y, group = des.a[rows], ts.y[rows], ts.group[rows]
    s = ts.s[rows].copy()
    if len(keep_bg):
        s[group < 0] *= ts.s[bg].sum() / ts.s[keep_bg].sum()  # the background keeps its total weight
    fold_of_place = np.empty(len(ts.place_y), dtype=np.int64)
    for cls in (0.0, 1.0):  # stratified by class
        idx = rng.permutation(np.flatnonzero(ts.place_y == cls))
        fold_of_place[idx] = np.arange(len(idx)) % CV_FOLDS
    fold = np.where(group < 0, rng.integers(0, CV_FOLDS, len(group)), fold_of_place[np.maximum(group, 0)])
    sign = 2 * y - 1
    best: tuple[float, float, np.ndarray, list[np.ndarray]] | None = None
    warm: list[np.ndarray | None] = [None] * CV_FOLDS
    rises = 0
    for c in C_GRID:
        if best is not None and time.perf_counter() > deadline:
            break
        oof = np.zeros(len(y))
        thetas = []
        for k in range(CV_FOLDS):
            tr, te = fold != k, fold == k
            th, _ = _fit(a[tr], y[tr], s[tr], c, warm[k], CV_MAXITER, deadline + CV_FIT_GRACE_S)
            warm[k] = th
            thetas.append(th)
            oof[te] = a[te] @ th
        loss = -float(s @ log_expit(sign * oof))
        if best is None or loss < best[1] - 1e-9:  # ties keep the smaller C (closer to m)
            best, rises = (c, loss, oof, thetas), 0
        else:
            rises += 1
            if rises >= 2:
                break
    assert best is not None
    c, _, oof, thetas = best
    places = np.arange(len(ts.place_y))
    return c, _auc(_place_scores(oof, group, places), ts.place_y), rows, oof, thetas


def _platt(z: np.ndarray, y: np.ndarray, s: np.ndarray) -> tuple[float, float]:
    """p = sigmoid(a*z + c0), fitted on weighted rows with a tiny ridge so separable data stays finite."""
    sign = 2 * y - 1

    def f(t: np.ndarray) -> tuple[float, np.ndarray]:
        u = sign * (t[0] * z + t[1])
        e = s * sign * expit(-u)
        return -float(s @ log_expit(u)) + 1e-3 * float(t @ t), -np.array([e @ z, e.sum()]) + 2e-3 * t

    res = minimize(f, np.array([1.0, 0.0]), jac=True, method="L-BFGS-B")
    return float(res.x[0]), float(res.x[1])


@dataclass(frozen=True)
class LrModel:
    w: np.ndarray  # (64,) the penalised part
    gamma: float
    b: float
    c: float
    m: np.ndarray  # (64,) the initial direction it is anchored on
    platt: tuple[float, float]
    positives: int
    negatives: int
    background: int
    thin_negatives: bool
    cv_auc: float | None
    ms_fit: float
    warnings: list[str]

    @property
    def weights(self) -> np.ndarray:
        """The 64 effective weights w + gamma*m: the model is one direction plus a bias."""
        return self.w + self.gamma * self.m

    @property
    def direction(self) -> list[float]:
        """What a refine round saves (Round.direction, LR_DIRECTION_DIM numbers): 64 effective weights, then b."""
        return [*map(float, self.weights), self.b]

    def score(self, x: np.ndarray) -> np.ndarray:
        return np.asarray(x, dtype=np.float64).reshape(-1, EMBED_DIM) @ self.weights + self.b

    def chance(self, z: np.ndarray | float) -> np.ndarray:
        """Calibrated chance that Haiku says yes, for code only (never shown as a percentage)."""
        return expit(self.platt[0] * np.asarray(z, dtype=np.float64) + self.platt[1])

    def info(self, forced: bool = False, ms_scan: float | None = None) -> LrInfo:
        return LrInfo(
            gamma=self.gamma,
            c=self.c,
            positives=self.positives,
            negatives=self.negatives,
            background=self.background,
            thin_negatives=self.thin_negatives,
            forced=forced,
            cv_auc=self.cv_auc,
            ms_fit=self.ms_fit,
            ms_scan=ms_scan,
        )


def fit_training_set(ts: TrainingSet, m: np.ndarray, c: float | None = None, seed: int = 0) -> LrModel:
    """Fit the anchored LR. c=None: cross-validate when there are enough places, else DEFAULT_C. Bounded in time:
    no new C after FIT_CV_BUDGET_S, and the final fit returns its best point at FIT_HARD_S. BLAS runs on one thread:
    the matrices are small, and on the search box every core is busy with scan processes (an OpenBLAS pool per core
    spinning against them is what made live fits take seconds to minutes)."""
    with threadpool_limits(limits=1, user_api="blas"):
        return _fit_training_set(ts, m, c, seed)


def _fit_training_set(ts: TrainingSet, m: np.ndarray, c: float | None, seed: int) -> LrModel:
    t0 = time.perf_counter()
    m = np.asarray(m, dtype=np.float64).reshape(EMBED_DIM)
    m = m / (np.linalg.norm(m) or 1.0)
    des = _Design(ts.x, ts.s, m)
    cv_auc, rows, oof, warm = None, None, None, None
    if c is None:
        if ts.positives >= CV_MIN_PLACES and ts.negatives >= CV_MIN_PLACES:
            c, cv_auc, rows, oof, thetas = _cross_validate(ts, des, seed, t0 + FIT_CV_BUDGET_S)
            warm = np.mean(thetas, axis=0)
        else:
            c = DEFAULT_C
    th, nit = _fit(des.a, ts.y, ts.s, c, warm, FINAL_MAXITER, t0 + FIT_HARD_S)
    w, gamma, b = des.unpack(th)
    warnings = list(ts.warnings)
    if gamma <= 1e-9:
        warnings.append("the labels pull against the initial direction: its weight was held at 0 (gamma >= 0)")
    if rows is not None and oof is not None:
        platt = _platt(oof, ts.y[rows], ts.s[rows])
    else:
        platt = _platt(des.a @ th, ts.y, ts.s)
    ms = (time.perf_counter() - t0) * 1000
    model = LrModel(
        w, gamma, b, c, m, platt, ts.positives, ts.negatives, ts.background, ts.thin_negatives, cv_auc, ms, warnings
    )
    for msg in warnings:
        log.warning(msg, extra={"positives": ts.positives, "negatives": ts.negatives})
    counts = {"positives": ts.positives, "negatives": ts.negatives, "background": ts.background}
    log.info(
        "lr fitted",
        extra=counts | {"dropped": ts.background_dropped, "c": c, "gamma": gamma, "ms_fit": ms, "iterations": nit},
    )
    return model


def fit_lr(
    places: list[TrainPlace],
    m: np.ndarray,
    background: np.ndarray,
    background_lonlat: np.ndarray,
    c: float | None = None,
    seed: int = 0,
) -> LrModel:
    """Build the training set and fit: the one call the search service's LR endpoint makes."""
    return fit_training_set(build_training_set(places, background, background_lonlat), m, c=c, seed=seed)
