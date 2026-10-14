"""Concept probes as data: a small model on per-cell features plus its decision threshold, training manifest and
metrics (docs/CONTEXT.md 5.5, docs/decisions.md D16-D17). Trained by the probes component; loaded and applied by
eval, search and index with numpy only (no scikit-learn).

model = {"type": "logistic" | "mlp", "mean": [...], "scale": [...], "layers": [{"W": [[...]], "b": [...]}, ...]}
Inputs are standardised with mean/scale, hidden layers use ReLU, the last layer has one output (the logit).
model = {"type": "ensemble", "members": [model, ...]}: the mean of the members' logits (e.g. one configuration trained
with several seeds; feasibility test 11 found seed-to-seed spread of up to ±0.1 P@100).
features names the blocks of earthgrep.features (["l80"] = the 64 AEF numbers of the cell itself).

Layout: {data_dir}/concepts/{concept}/{version}/probe.json. The version is a short hash of features + model + manifest,
so the same training run always gets the same version and a different one never overwrites it. Files written before
D17 (top-level weights/bias) load as a logistic model on ["l80"].
"""

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np


@dataclass
class Probe:
    concept: str
    threshold: float  # probability at which an object counts as a detection (chosen on validation states, unrounded)
    features: list[str] = field(default_factory=lambda: ["l80"])
    model: dict = field(default_factory=dict)
    manifest: dict = field(default_factory=dict)  # data, states, sampling, model settings
    metrics: dict = field(default_factory=dict)  # validation numbers
    created: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    version: str = ""

    def __post_init__(self) -> None:
        if not self.version:
            payload = json.dumps({"f": self.features, "m": self.model, "x": self.manifest}, sort_keys=True)
            self.version = hashlib.sha256(payload.encode()).hexdigest()[:10]
        members = self.model.get("members", []) if self.model.get("type") == "ensemble" else [self.model]
        if not members:
            raise ValueError("an ensemble needs members")
        self._nets = [_compile(m) for m in members]

    @classmethod
    def ensemble(cls, members: list[Probe], threshold: float = 0.5, **kw: Any) -> Probe:
        """Mean of the members' logits. Members must share concept and features (and should share training data)."""
        if not members or len({(m.concept, tuple(m.features)) for m in members}) != 1:
            raise ValueError("ensemble members must exist and share concept and features")
        model = {"type": "ensemble", "members": [m.model for m in members]}
        return cls(members[0].concept, threshold, list(members[0].features), model, **kw)

    @classmethod
    def logistic(
        cls, concept: str, weights: list[float], bias: float, threshold: float, features: list[str] | None = None,
        mean: list[float] | None = None, scale: list[float] | None = None, **kw: Any,
    ) -> Probe:  # fmt: skip
        n = len(weights)
        model = {
            "type": "logistic",
            "mean": mean or [0.0] * n,
            "scale": scale or [1.0] * n,
            "layers": [{"W": [[w] for w in weights], "b": [bias]}],
        }
        return cls(concept, threshold, features or ["l80"], model, **kw)

    @property
    def is_linear(self) -> bool:
        return self.model["type"] == "logistic"

    def linear_weights(self) -> tuple[np.ndarray, float]:
        """(w, b) on raw features for a logistic probe: logit = x @ w + b (the standardiser folded in)."""
        if not self.is_linear:
            raise ValueError("only logistic probes are linear")
        mean, scale, layers = self._nets[0]
        W, b = layers[0]
        w = W[:, 0] / scale
        return w.astype(np.float32), float(b[0] - mean @ w)

    def logit(self, x: np.ndarray) -> np.ndarray:
        """x: (n, d) features as built by earthgrep.features for self.features."""
        return np.mean([_forward(net, x) for net in self._nets], axis=0)

    @property
    def threshold_logit(self) -> float:
        """The threshold on the logit scale (what scorers return; inf for a threshold of 1)."""
        p = min(max(self.threshold, 0.0), 1.0)
        return float("inf") if p >= 1 else float("-inf") if p <= 0 else math.log(p / (1 - p))

    @staticmethod
    def probability(logits: np.ndarray) -> np.ndarray:
        """For display only: float32 rounds to exactly 1 above a logit of ~17, so rank and threshold on logits."""
        return (1.0 / (1.0 + np.exp(-np.clip(logits, -30, 30)))).astype(np.float32)

    def predict(self, x: np.ndarray) -> np.ndarray:
        return self.probability(self.logit(x))

    def save(self, concepts_dir: Path) -> Path:
        out = Path(concepts_dir) / self.concept / self.version / "probe.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        d = {k: v for k, v in asdict(self).items() if not k.startswith("_")}
        out.write_text(json.dumps(d, indent=1))
        return out

    @classmethod
    def load(cls, path: Path) -> Probe:
        d = json.loads(Path(path).read_text())
        if "weights" in d:  # written before D17: logistic on l80, no standardiser
            w, b = d.pop("weights"), d.pop("bias")
            version = d.pop("version", "")
            return cls.logistic(d.pop("concept"), w, b, d.pop("threshold"), version=version, **d)
        return cls(**d)


_Net = tuple[np.ndarray, np.ndarray, list[tuple[np.ndarray, np.ndarray]]]


def _compile(model: dict) -> _Net:
    if model.get("type") not in ("logistic", "mlp"):
        raise ValueError(f"unknown model type {model.get('type')!r}")
    layers = [(np.asarray(L["W"], np.float32), np.asarray(L["b"], np.float32)) for L in model["layers"]]
    return np.asarray(model["mean"], np.float32), np.asarray(model["scale"], np.float32), layers


def _forward(net: _Net, x: np.ndarray) -> np.ndarray:
    mean, scale, layers = net
    h = (x - mean) / scale
    for W, b in layers[:-1]:
        h = np.maximum(h @ W + b, 0)
    W, b = layers[-1]
    return (h @ W + b)[:, 0]


def latest(concepts_dir: Path, concept: str) -> Path:
    """probe.json of the most recently created version of a concept."""
    paths = list((Path(concepts_dir) / concept).glob("*/probe.json"))
    if not paths:
        raise FileNotFoundError(
            f"no trained probe for {concept!r}; run: python -m earthgrep_probes train --concept {concept}"
        )
    return max(paths, key=lambda p: json.loads(p.read_text())["created"])
