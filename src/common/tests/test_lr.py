"""P35 LR library on synthetic 64-number unit vectors.

Cells are unit(mu + noise + a_t*t + a_u*u): mu is what all cells share, t the planted "is the thing" direction and u a
look-alike feature the examples also carry. The initial direction m (mean of the examples) mixes t and u; checked
look-alikes (u only) should teach the LR to drop u and move towards t.
"""

from collections.abc import Callable

import numpy as np
import pytest

from earthgrep import lr
from earthgrep.agent_schemas import LR_DIRECTION_DIM, MAX_BEST_CELLS, LrInfo

D = 64


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


class World:
    def __init__(self, seed: int = 1) -> None:
        self.rng = np.random.default_rng(seed)
        self.mu = unit(self.rng.normal(size=D))
        t = self.rng.normal(size=D)
        t -= (t @ self.mu) * self.mu
        self.t = unit(t)
        u = self.rng.normal(size=D)
        u -= (u @ self.mu) * self.mu + (u @ self.t) * self.t
        self.u = unit(u)

    def cells(self, n: int, a_t: float, a_u: float) -> np.ndarray:
        return unit(self.mu + unit(self.rng.normal(size=(n, D))) + a_t * self.t + a_u * self.u)

    def lonlat(self, n: int, lon: float = -71.0, lat: float = 42.0, spread: float = 0.0) -> np.ndarray:
        return np.column_stack([lon + self.rng.uniform(-spread, spread, n), lat + self.rng.uniform(-spread, spread, n)])

    def background(self, n: int = 5000) -> tuple[np.ndarray, np.ndarray]:
        return self.cells(n, 0, 0), self.lonlat(n, -75, 43, 3)

    def examples(self, n: int = 3) -> list[lr.TrainPlace]:
        return [lr.example_place(self.cells(30, 0.3, 0.3), self.lonlat(30, -71 + i, 42, 0.002)) for i in range(n)]


def initial_direction(places: list[lr.TrainPlace]) -> np.ndarray:
    return unit(np.mean([p.cells.mean(axis=0) for p in places], axis=0))


def auc(f: Callable[[np.ndarray], np.ndarray], yes: np.ndarray, no: np.ndarray) -> float:
    out = lr._auc(np.r_[f(yes), f(no)], np.r_[np.ones(len(yes)), np.zeros(len(no))])
    assert out is not None
    return out


def test_recovers_planted_direction() -> None:
    w = World()
    ex = w.examples()
    m = initial_direction(ex)
    yes = [lr.checked_place(w.cells(10, 0.3, 0.3), 1.0) for _ in range(20)]
    no = [lr.checked_place(w.cells(10, 0.0, 0.3), -1.0) for _ in range(20)]
    model = lr.fit_lr(ex + yes + no, m, *w.background())
    assert model.cv_auc is not None
    assert model.c in lr.C_GRID
    test_yes, test_no = w.cells(1000, 0.3, 0.3), w.cells(1000, 0.0, 0.3)
    assert auc(model.score, test_yes, test_no) > auc(lambda x: x @ m, test_yes, test_no) + 0.05
    assert unit(model.weights) @ w.t > m @ w.t + 0.1  # moved towards the planted direction
    assert model.chance(model.score(test_yes)).mean() > model.chance(model.score(test_no)).mean() + 0.2
    assert model.ms_fit < 2000


def test_stays_near_m_with_few_labels() -> None:
    w = World(2)
    ex = w.examples()
    model = lr.fit_lr(ex, m := initial_direction(ex), *w.background())
    assert model.cv_auc is None
    assert model.c == lr.DEFAULT_C
    assert unit(model.weights) @ m > 0.99
    assert model.gamma > 0
    assert model.thin_negatives
    assert any("background" in s for s in model.warnings)


def test_weight_split_per_place() -> None:
    w = World(3)
    big = lr.example_place(w.cells(200, 0.3, 0.3))
    small = [lr.example_place(w.cells(1, 0.3, 0.3)) for _ in range(3)]
    likely_no = lr.checked_place(w.cells(25, 0, 0.3), -0.5)
    user_no = lr.checked_place(w.cells(4, 0, 0.3), -1.0, user=True)
    unsure = lr.checked_place(w.cells(10, 0, 0), 0.0)
    assert len(big.cells) == 20
    assert len(likely_no.cells) == MAX_BEST_CELLS
    ts = lr.build_training_set([big, *small, likely_no, user_no, unsure], *w.background(100))
    sums = [ts.s[ts.group == g].sum() for g in range(len(ts.place_y))]
    assert sums == pytest.approx([1, 1, 1, 1, 0.5, lr.USER_MARK_WEIGHT])  # unsure left out
    assert ts.positives == 4
    assert ts.negatives == 2
    assert ts.s[ts.group < 0].sum() == pytest.approx(4.0)  # background as heavy as all yes places


def test_example_keeps_cells_closest_to_its_average() -> None:
    w = World(4)
    x = np.vstack([w.cells(20, 0.3, 0.3), unit(w.rng.normal(size=(10, D)))])
    p = lr.example_place(x, w.lonlat(30))
    assert len(p.cells) == 20
    assert p.lonlat is not None
    assert p.lonlat.shape == (20, 2)
    kept = {tuple(np.round(c, 6)) for c in p.cells}
    assert sum(tuple(np.round(c, 6)) in kept for c in x[20:]) <= 2  # the off-type cells mostly dropped
    assert len(lr.example_place(x[0]).cells) == 1  # a point example: its one cell


def test_background_excludes_cells_near_a_yes() -> None:
    w = World(5)
    ex = [lr.example_place(w.cells(5, 0.3, 0.3), w.lonlat(5, -71.0 + i, 42.0)) for i in range(3)]
    no = lr.checked_place(w.cells(3, 0, 0), -1.0, w.lonlat(3, -73.0, 42.0))
    # 0.003 deg lat ~ 330 m (dropped), 0.006 deg ~ 670 m (kept); cells near the "no" place are kept
    bll = np.array([[-71.0, 42.003], [-71.0, 42.006], [-70.0, 41.997], [-73.0, 42.0], [-80.0, 30.0]])
    ts = lr.build_training_set([*ex, no], w.cells(5, 0, 0), bll)
    assert ts.background == 3
    assert ts.background_dropped == 2
    assert len(ts.x[ts.group < 0]) == 3


def test_few_negatives_warns_but_fits(caplog: pytest.LogCaptureFixture) -> None:
    w = World(6)
    ex = w.examples(4)
    no = [lr.checked_place(w.cells(10, 0, 0.3), -1.0) for _ in range(2)]
    model = lr.fit_lr(ex + no, initial_direction(ex), *w.background(2000))
    assert model.thin_negatives
    assert model.negatives == 2
    assert model.positives == 4
    info = model.info(forced=True, ms_scan=12.0)
    assert isinstance(info, LrInfo)
    assert info.thin_negatives
    assert info.forced
    assert info.background == model.background


def test_direction_is_65_numbers_and_scores_match() -> None:
    w = World(8)
    ex = w.examples()
    model = lr.fit_lr(ex, initial_direction(ex), *w.background(1000), c=10.0)
    d = model.direction
    assert len(d) == LR_DIRECTION_DIM
    assert model.c == 10.0
    x = w.cells(50, 0.3, 0.3)
    assert x @ np.array(d[:64]) + d[64] == pytest.approx(model.score(x))


def test_enough_negatives_no_warning() -> None:
    w = World(9)
    ex = w.examples()
    no = [lr.checked_place(w.cells(5, 0, 0.3), -0.5) for _ in range(6)]
    ts = lr.build_training_set(ex + no, *w.background(500))
    assert not ts.thin_negatives
    assert ts.warnings == []
    with pytest.raises(lr.LrError):  # G3: at least 3 yes places
        lr.build_training_set(ex[:2] + no, *w.background(100))


def test_fit_is_time_bounded_on_separable_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live box: one fit took 153 s at C=100. Perfectly separable labels, a tiny budget: it still returns a model."""
    w = World(11)
    ex = [lr.example_place(w.cells(20, 3.0, 0)) for _ in range(12)]
    no = [lr.checked_place(w.cells(10, -3.0, 0), -1.0) for _ in range(12)]
    monkeypatch.setattr(lr, "FIT_CV_BUDGET_S", 0.0)
    monkeypatch.setattr(lr, "CV_FIT_GRACE_S", 0.0)
    monkeypatch.setattr(lr, "FIT_HARD_S", 0.05)
    model = lr.fit_lr(ex + no, initial_direction(ex), *w.background(5000))
    assert model.ms_fit < 1500
    assert model.c == lr.C_GRID[0]  # no time for a second C
    assert np.isfinite(model.direction).all()
    assert auc(model.score, w.cells(200, 3.0, 0), w.cells(200, -3.0, 0)) > 0.99


def test_centred_design_gives_the_same_model() -> None:
    w = World(12)
    ex = w.examples()
    ts = lr.build_training_set(ex, *w.background(2000))
    m = initial_direction(ex)
    des = lr._Design(ts.x, ts.s, m)
    th, _ = lr._fit(des.a, ts.y, ts.s, 10.0)
    wv, gamma, b = des.unpack(th)
    z_design, z_plain = des.a @ th, ts.x @ (wv + gamma * m) + b
    assert z_plain == pytest.approx(z_design, abs=1e-5)  # float32 cells


def test_gamma_never_negative_without_background() -> None:
    """E2: with no background, labels where the anchor ranks the no places higher gave gamma < 0 (ranking inverted).
    Here m points at the look-alike u more than at the thing t, and only checked places train the model."""
    w = World(13)
    yes = [lr.checked_place(w.cells(10, 0.3, 0.0), 1.0) for _ in range(12)]
    no = [lr.checked_place(w.cells(10, 0.0, 0.6), -1.0) for _ in range(12)]
    m = unit(0.3 * w.t + 1.0 * w.u + w.mu)
    empty = np.empty((0, D)), np.empty((0, 2))
    model = lr.fit_lr(yes + no, m, *empty, c=1.0)
    assert model.background == 0
    assert model.gamma >= 0
    assert any("held at 0" in s for s in model.warnings)
    assert auc(model.score, w.cells(300, 0.3, 0.0), w.cells(300, 0.0, 0.6)) > 0.9  # w alone still separates
