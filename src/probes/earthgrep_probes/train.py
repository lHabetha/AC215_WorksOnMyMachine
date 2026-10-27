"""Fit a concept probe on per-cell features (docs/CONTEXT.md 5.5, docs/decisions.md D16-D17).

Features come from earthgrep.features (["l80"] = the cell's own 64 numbers; "l320", "n3", "l40sd" add context and
texture) and are standardised. Round 1 fits a logistic model on positives against random negatives; round 2 adds hard
negatives mined with the round-1 model and fits the final model: logistic (C chosen by state-grouped cross-validation
on average precision) or a one-hidden-layer MLP (classes balanced by sample weights). Both report the same
state-grouped cross-validated average precision, so a state's cells never sit on both sides of a split.
The decision threshold is chosen on validation states with the same object-level protocol as the evaluation
(docs/decisions.md D11): the lowest peak probability at which object precision is still >= target.
"""

import math
import time
from collections.abc import Callable

import geopandas as gpd
import numpy as np
from shapely.geometry.base import BaseGeometry
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.model_selection import GroupKFold
from sklearn.neural_network import MLPClassifier

from earthgrep.concepts import Probe
from earthgrep.features import FeatureBuilder, Fetcher
from earthgrep.runlog import get_logger
from earthgrep_eval import registry_eval
from earthgrep_index.layerview import LayerView
from earthgrep_probes.dataset import (
    KIND_HARD,
    KIND_POS,
    KIND_RANDOM,
    LabelGrid,
    Samples,
    hard_negatives,
    positives_and_random,
)

log = get_logger("probes")
C_GRID = (0.1, 1.0, 10.0)


MLP_HIDDEN = 64
MLP_ALPHA = 1e-4


def _standardise(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = x.mean(axis=0)
    scale = x.std(axis=0)
    return mean.astype(np.float32), np.where(scale > 1e-6, scale, 1.0).astype(np.float32)


def _logistic(x: np.ndarray, y: np.ndarray, c: float) -> LogisticRegression:
    return LogisticRegression(C=c, class_weight="balanced", max_iter=2000).fit(x, y)


def _mlp(x: np.ndarray, y: np.ndarray, seed: int) -> MLPClassifier:
    w = np.where(y == 1, len(y) / (2 * max(1, y.sum())), len(y) / (2 * max(1, len(y) - y.sum())))
    m = MLPClassifier(hidden_layer_sizes=(MLP_HIDDEN,), alpha=MLP_ALPHA, early_stopping=True, random_state=seed)
    return m.fit(x, y, sample_weight=w)


def grouped_cv(
    s: Samples, fit: Callable[[np.ndarray, np.ndarray], LogisticRegression | MLPClassifier], folds: int = 5
) -> float:
    """Mean average precision over state-grouped folds (nan with fewer than 2 states)."""
    groups = np.unique(s.state)
    if len(groups) < 2:
        return float("nan")
    aps = []
    for tr, te in GroupKFold(n_splits=min(folds, len(groups))).split(s.x, s.y, s.state):
        if s.y[te].min() == s.y[te].max():
            continue  # a fold without both classes says nothing
        m = fit(s.x[tr], s.y[tr])
        score = m.decision_function(s.x[te]) if isinstance(m, LogisticRegression) else m.predict_proba(s.x[te])[:, 1]
        aps.append(average_precision_score(s.y[te], score))
    return round(float(np.mean(aps)), 4)


def choose_c(s: Samples, folds: int = 5) -> tuple[float, dict[float, float]]:
    """C with the best state-grouped cross-validated average precision (C = 1 with fewer than 2 states)."""
    if len(np.unique(s.state)) < 2:
        return 1.0, {}
    scores = {c: grouped_cv(s, lambda x, y, c=c: _logistic(x, y, c), folds) for c in C_GRID}
    return max(scores, key=scores.__getitem__), scores


def choose_threshold(objects: list[tuple[float, bool]], target_precision: float) -> tuple[float, float, int]:
    """Lowest object score s with precision(objects scoring >= s) >= target. Returns (threshold, precision, n)."""
    if not objects:
        return 0.5, float("nan"), 0
    ranked = sorted(objects, key=lambda o: -o[0])
    tp = np.cumsum([o[1] for o in ranked])
    prec = tp / np.arange(1, len(ranked) + 1)
    ok = np.flatnonzero(prec >= target_precision)
    if len(ok):
        return float(ranked[ok[-1]][0]), float(prec[ok[-1]]), int(ok[-1]) + 1
    # never reaches the target: take the most precise prefix of at least 10 objects (or all, if fewer)
    start = min(9, len(prec) - 1)
    i = int(np.argmax(prec[start:])) + start
    return float(ranked[i][0]), float(prec[i]), i + 1


def train(
    concept: str,
    layer: LayerView,
    registry: gpd.GeoDataFrame,
    shapes: dict[str, BaseGeometry],
    train_states: list[str],
    val_states: list[str],
    test_states: list[str],
    year: int,
    registry_name: str,
    features: list[str] | None = None,
    model: str = "logistic",
    per_site: int = 50,
    random_rate: float = 2e-4,
    hard_per_tile: int = 100,
    target_precision: float = 0.8,
    seed: int = 0,
    fetch: Fetcher | None = None,
) -> Probe:
    features = features or ["l80"]
    if set(train_states) & set(val_states + test_states) or set(val_states) & set(test_states):
        raise ValueError("train, validation and test states must not overlap")
    if model not in ("logistic", "mlp"):
        raise ValueError(f"unknown model {model!r}")
    rng = np.random.default_rng(seed)
    t0 = time.time()
    fb = FeatureBuilder(layer.layer_dir.parent, features, base_m=layer.level_m, fetch=fetch)
    grid = LabelGrid(layer, {s: shapes[s] for s in train_states}, registry, year)
    log.info("training tiles", extra={"tiles": len(grid.tiles), "states": len(train_states), "features": features})
    pos, rand = positives_and_random(grid, fb, per_site, random_rate, rng)
    log.info("sampled", extra={"positives": len(pos), "sites": len(np.unique(pos.site)), "random": len(rand)})

    r1 = Samples.concat([pos, rand])
    mean, scale = _standardise(r1.x)
    r1.x = (r1.x - mean) / scale
    c1, cv1 = choose_c(r1)
    m1 = _logistic(r1.x, r1.y, c1)
    w1, b1 = m1.coef_[0].astype(np.float32), float(m1.intercept_[0])
    hard = hard_negatives(grid, fb, lambda x: ((x - mean) / scale) @ w1 + b1, hard_per_tile)
    log.info("hard negatives", extra={"n": len(hard), "c1": c1, "cv_ap": cv1})

    r2 = Samples.concat([pos, rand, hard])
    mean, scale = _standardise(r2.x)
    r2.x = (r2.x - mean) / scale
    if model == "logistic":
        c2, cv2 = choose_c(r2)
        m2 = _logistic(r2.x, r2.y, c2)
        settings = {"type": "logistic", "class_weight": "balanced", "C": c2, "rounds": 2}
        probe = Probe.logistic(
            concept, m2.coef_[0].astype(float).tolist(), float(m2.intercept_[0]), 0.5, features,
            mean.astype(float).tolist(), scale.astype(float).tolist(),
        )  # fmt: skip
    else:
        cv2 = {"mlp": grouped_cv(r2, lambda x, y: _mlp(x, y, seed), folds=3)}
        m2 = _mlp(r2.x, r2.y, seed)
        settings = {"type": "mlp", "hidden": [MLP_HIDDEN], "alpha": MLP_ALPHA, "balanced": "sample_weight",
                    "early_stopping": True, "epochs": int(m2.n_iter_), "rounds": 2}  # fmt: skip
        layers = [{"W": W.astype(float).tolist(), "b": b.astype(float).tolist()}
                  for W, b in zip(m2.coefs_, m2.intercepts_, strict=True)]  # fmt: skip
        model_d = {"type": "mlp", "mean": mean.astype(float).tolist(), "scale": scale.astype(float).tolist(),
                   "layers": layers}  # fmt: skip
        probe = Probe(concept, 0.5, features, model_d)
    log.info("fitted", extra={"model": model, "cv_ap": cv2, "seconds": round(time.time() - t0, 1)})

    probe.manifest = {
        "registry": registry_name,
        "layer": {"year": year, "level_m": layer.level_m, "tiles": len(layer.tiles)},
        "features": features,
        "states": {"train": train_states, "validation": val_states, "test": test_states},
        "sampling": {
            "per_site": per_site,
            "random_rate": random_rate,
            "hard_per_tile": hard_per_tile,
            "exclude_m": 500,
            "positive": "footprints of sites operating before the layer year, eroded by half a cell",
            "hard_negatives": "mined with a round-1 logistic model on the same features",
            "seed": seed,
        },
        "counts": {
            "positive_cells": int((r2.kind == KIND_POS).sum()),
            "positive_sites": len(np.unique(pos.site)),
            "random_negatives": int((r2.kind == KIND_RANDOM).sum()),
            "hard_negatives": int((r2.kind == KIND_HARD).sum()),
        },
        "model": settings,
    }
    probe.version = ""
    probe.__post_init__()  # version from the final manifest
    probe.metrics = {"cv_average_precision": {"round1": cv1, "round2": cv2}}

    validate(probe, layer, registry, shapes, val_states, year, target_precision, fetch)
    probe.metrics["train_seconds"] = round(time.time() - t0, 1)
    return probe


def validate(
    probe: Probe,
    layer: LayerView,
    registry: gpd.GeoDataFrame,
    shapes: dict[str, BaseGeometry],
    val_states: list[str],
    year: int,
    target_precision: float = 0.8,
    fetch: Fetcher | None = None,
) -> None:
    """Choose the threshold on the validation states, with the evaluation's object protocol; sets probe.threshold and
    probe.metrics["validation" | "threshold"]."""
    scorer = registry_eval.probe_scorer(layer, probe, fetch)
    val, objects = {}, []
    for st in val_states:
        r = registry_eval.evaluate_state(
            layer, scorer, st, shapes[st], registry, year, [], rules=registry_eval.PROBE_RULES, count_thresholds=(0.0,)
        )
        objects += [(s, bool(tp)) for s, tp in r["objects"]]
        val[st] = {"n_true": r["n_true"], "precision": r["precision"], "recall": r["recall"], "strict": r["strict"]}
    thr, prec, n_obj = choose_threshold(objects, target_precision)  # object scores are logits
    probe.threshold = 1 / (1 + math.exp(-thr))  # unrounded: an MLP's threshold can sit at 0.99999...
    probe.metrics |= {
        "validation": val,
        "threshold": {
            "target_precision": target_precision,
            "precision": round(prec, 4),
            "objects_at_or_above": n_obj,
            "logit": round(thr, 4),
        },
    }
