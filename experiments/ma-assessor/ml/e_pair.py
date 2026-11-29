"""Approach E: one network that sees BOTH photos and marks what is new (or gone). Replaces D, which failed (README).

U-Net (ResNet-34, started from the building U-Net of `b_seg.py`) on 8 channels: RGBN 2023 + RGBN 2025 at 0.30 m.
Outputs (independent): building, pool, flat (deck, patio, paving), solar, gone, site. Training pictures:
- Real pairs without labels count as "no change". This teaches flipped shadows, roof lean and the softer 2023 photo.
  About one view in seven does hold a change, so pixels where the model is very sure (p > 0.9, from epoch 2) are
  ignored there instead of punished.
- `dev` labels: sure outlines are positives, unsure outlines and `unclear` views are ignored. Never `test`.
- Pasted objects: roofs cut along MassGIS outlines, drawn pools, paving, sand and solar panels (`synth.py`), and
  real new objects cut out of dev views. An object is pasted into 2025 only (= new), into BOTH years (= no change, so
  that the network cannot learn "pasted = new") or into 2023 only (a roof = gone, anything else = no change).

2-fold cross-fitting by parcel, for the pictures, the labels AND the cut-outs: a view is always scored by the model
that never saw it, its label or its objects. New parcels use the model of their own fold as well.

    python e_pair.py train <fold> [--labels dev.jsonl] [--epochs 6]
    python e_pair.py predict
    python e_pair.py change <out.jsonl>
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from b_seg import CACHE, CROP, RES, augment, build_model, fold_of, prefetch
from common import (
    DATA,
    WORK,
    View,
    cand,
    device,
    load_views,
    mask_polys,
    outlines,
    parcel_mask,
    read_jsonl,
    write_jsonl,
)
from d_pool import M4, S4
from synth import CLASSES, IGNORE, paste

PROB = WORK / "e_prob"
OUT = ("building", "pool", "flat", "solar", "gone", "site")
OF_KIND = {
    "new_building": "building",
    "addition": "building",
    "outbuilding": "building",
    "pool": "pool",
    "deck": "flat",
    "paving": "flat",
    "solar": "solar",
    "demolition": "gone",
    "site_work": "site",
}
MIN_M2 = {"building": 3.0, "pool": 5.0, "flat": 5.0, "solar": 3.0, "gone": 5.0, "site": 15.0}
Arr = np.ndarray
Cut = tuple[str, Arr, Arr]


def dev_labels(path: Path) -> dict[str, dict[str, Any]]:
    return {f"{r['parcel_id']}_{r['view']}": r for r in read_jsonl(path) if r.get("split") == "dev"}


def targets(r: dict[str, Any] | None, shape: tuple[int, int]) -> tuple[Arr, Arr]:
    """(one mask per output, ignore mask) of a view."""
    y = np.zeros((len(OUT), *shape), np.uint8)
    ig = np.zeros(shape, np.uint8)
    if r is None:
        return y, ig
    if r["verdict"] == "unclear":
        ig[:] = 1
    for c in r.get("changes", []):
        if len(c.get("where", [])) < 3:
            continue
        m = np.zeros(shape, np.uint8)
        q = np.round(np.array(c["where"], float) / 1000 * [shape[1], shape[0]]).astype(np.int32)
        cv2.fillPoly(m, [q], 1)
        out = OF_KIND.get(c["kind"])
        if c.get("sure") and out:
            y[OUT.index(out)] = np.maximum(y[OUT.index(out)], m)
            ig &= 1 - m
        else:
            ig = np.maximum(ig, np.asarray(cv2.dilate(m, np.ones((5, 5), np.uint8)), np.uint8))
    return y, ig


class Roofs:
    """Roofs cut along MassGIS outlines from the 0.30 m pictures, in the shape that `synth.paste` expects."""

    def __init__(self, data: list[dict[str, Arr]], rng: np.random.Generator) -> None:
        self.items: dict[str, list[tuple[Arr, Arr]]] = {"a": [], "b": []}
        for i in rng.choice(len(data), min(500, len(data)), replace=False):
            d = data[int(i)]
            n, lab, st, _ = cv2.connectedComponentsWithStats(d["bld"])
            h, w = d["bld"].shape
            for j in range(1, n):
                x0, y0, bw, bh, area = st[j]
                if not 6 <= area * RES**2 <= 260 or x0 == 0 or y0 == 0 or x0 + bw == w or y0 + bh == h:
                    continue
                sl = (slice(y0, y0 + bh), slice(x0, x0 + bw))
                m = cv2.erode((lab[sl] == j).astype(np.uint8), np.ones((3, 3), np.uint8), borderValue=0).astype(bool)
                for t in ("a", "b"):
                    crop = d[t][sl].astype(np.float32)
                    if m.any() and crop[m][:, :3].mean() >= 40:
                        self.items[t].append((crop, m))

    def pick(self, t: str, rng: np.random.Generator) -> tuple[Arr, Arr]:
        crop, m = self.items[t][int(rng.integers(len(self.items[t])))]
        k = int(rng.integers(4))
        return np.rot90(crop, k).copy(), np.rot90(m, k).copy()


def cutouts(data: list[dict[str, Arr]], labels: list[dict[str, Any] | None]) -> list[Cut]:
    """Real new objects of the dev views (2025 photo), with a thin rim."""
    out: list[Cut] = []
    for d, r in zip(data, labels, strict=True):
        y, _ = targets(r, d["bld"].shape)
        for name in ("pool", "solar", "flat", "building"):
            n, lab, st, _ = cv2.connectedComponentsWithStats(y[OUT.index(name)])
            for j in range(1, n):
                x0, y0, w, h, area = st[j]
                if area < 20 or area * RES**2 > 250:
                    continue
                sl = (slice(y0, y0 + h), slice(x0, x0 + w))
                out.append((name, d["b"][sl].astype(np.float32), np.asarray(lab[sl] == j)))
    return out


def place(ok: Arr, rng: np.random.Generator) -> tuple[int, int] | None:
    ys, xs = np.nonzero(ok)
    if not len(ys):
        return None
    i = int(rng.integers(len(ys)))
    return int(ys[i]), int(xs[i])


def put(imgs: list[Arr], patch: Arr, m: Arr, at: tuple[int, int]) -> Arr:
    """Blend a patch into every picture; returns its mask (what falls outside is cut off)."""
    h, w = imgs[0].shape[:2]
    full = np.zeros((h, w), np.float32)
    src = np.zeros_like(imgs[0])
    ph, pw = m.shape
    y0, x0 = at[0] - ph // 2, at[1] - pw // 2
    ya, xa, yb, xb = max(0, y0), max(0, x0), min(h, y0 + ph), min(w, x0 + pw)
    cut = (slice(ya - y0, yb - y0), slice(xa - x0, xb - x0))
    full[ya:yb, xa:xb] = m[cut]
    src[ya:yb, xa:xb] = patch[cut]
    al = (cv2.GaussianBlur(full, (0, 0), 0.6) * (full > 0))[..., None]
    for img in imgs:
        img[:] = img * (1 - al) + src * al
    return full > 0


def panels(rng: np.random.Generator) -> tuple[Arr, Arr]:
    """Drawn solar panels: a near-black block, sometimes with a fine grid, sometimes with a missing corner."""
    h, w = int(rng.integers(6, 18)), int(rng.integers(8, 36))
    v = rng.uniform(22, 60)
    p = np.ones((h, w, 4), np.float32) * np.array([v, v, v * rng.uniform(1.0, 1.35), v * rng.uniform(0.6, 1.1)])
    if rng.random() < 0.4:
        p[:: int(rng.integers(4, 7))] += 25
        p[:, :: int(rng.integers(3, 6))] += 25
    m = np.ones((h, w), bool)
    if rng.random() < 0.4:
        m[: h // 2, : w // 3] = False
    return turn(p + rng.normal(0, 4, p.shape).astype(np.float32), m, rng)


def turn(p: Arr, m: Arr, rng: np.random.Generator) -> tuple[Arr, Arr]:
    """Any angle, +-20 % size, small brightness change."""
    h, w = m.shape
    s = rng.uniform(0.8, 1.2)
    r = int(np.ceil(np.hypot(h, w) * s)) + 2
    t = cv2.getRotationMatrix2D((w / 2, h / 2), float(rng.uniform(0, 360)), s)
    t[:, 2] += [r / 2 - w / 2, r / 2 - h / 2]
    p2 = cv2.warpAffine(p, t, (r, r), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    m2 = cv2.warpAffine(m.astype(np.uint8), t, (r, r), flags=cv2.INTER_NEAREST)
    return np.clip(p2 * rng.uniform(0.85, 1.15), 0, 255).astype(np.float32), m2.astype(bool)


def add_objects(a: Arr, b: Arr, y: Arr, ig: Arr, bld: Arr, roofs: Roofs, cuts: list[Cut],
                sun: dict[str, dict[str, float]], rng: np.random.Generator) -> None:  # fmt: skip
    used = y.any(0) | (ig > 0)
    k7 = np.ones((7, 7), np.uint8)
    for _ in range(int(rng.integers(1, 4))):
        mode = str(rng.choice(["new", "both", "old"], p=[0.6, 0.3, 0.1]))
        free = ~cv2.dilate((bld | used).astype(np.uint8), k7).astype(bool)
        on_roof = cv2.erode((bld & ~used).astype(np.uint8), k7).astype(bool)
        imgs = {"new": [b], "both": [a, b], "old": [a]}[mode]
        pick = rng.random()
        if pick < 0.5:  # a patch: a drawn solar panel or a real cut-out
            if pick < 0.2 or not cuts:
                name, (p, m) = "solar", panels(rng)
            else:
                name = str(rng.choice(sorted({c[0] for c in cuts})))
                same = [c for c in cuts if c[0] == name]
                _, p, m = same[int(rng.integers(len(same)))]
                p, m = turn(p, m, rng)
            at = place(on_roof if name == "solar" else free, rng)
            if at is None or not m.any():
                continue
            full = put(imgs, p, m, at)
            if mode == "new":
                y[OUT.index(name)][full] = 1
            elif mode == "old" and name == "building":
                y[OUT.index("gone")][full] = 1
        else:
            kind = str(rng.choice(["building", "pool", "flat", "site"], p=[0.4, 0.3, 0.2, 0.1]))
            seed = int(rng.integers(1 << 31))
            full = np.zeros(bld.shape, bool)
            for img in imgs:  # the same seed draws the same object; its shadow follows that flight's sun
                t = "a" if img is a else "b"
                lab = np.zeros(bld.shape, np.uint8)
                s = {"a": sun[t], "b": sun[t]}
                paste(kind, img, img, lab, free.copy(), bld, roofs, s, np.random.default_rng(seed), RES)
                full |= lab > 0
            if mode == "new":
                for n in ("building", "pool", "flat", "site"):
                    y[OUT.index(n)][lab == CLASSES.index(n)] = 1
                ig[lab == IGNORE] = 1
            elif mode == "old" and kind == "building":
                y[OUT.index("gone")][lab == CLASSES.index("building")] = 1
                ig[lab == IGNORE] = 1
        used |= full


def crop_of(d: dict[str, Arr], r: dict[str, Any] | None, roofs: Roofs, cuts: list[Cut],
            sun: dict[str, dict[str, float]], rng: np.random.Generator) -> tuple[Arr, Arr, Arr, bool]:  # fmt: skip
    h, w = d["bld"].shape
    y, ig = targets(r, (h, w))
    ph, pw = max(0, CROP - h), max(0, CROP - w)
    a, b = (np.pad(d[t], ((0, ph), (0, pw), (0, 0)), mode="reflect") for t in ("a", "b"))
    y = np.pad(y, ((0, 0), (0, ph), (0, pw)))
    ig = np.pad(ig, ((0, ph), (0, pw)), constant_values=1)
    bld = np.pad(d["bld"], ((0, ph), (0, pw)))
    hh, ww = h + ph - CROP, w + pw - CROP
    y0, x0 = int(rng.integers(0, hh + 1)), int(rng.integers(0, ww + 1))
    pos = np.argwhere(y.any(0))
    if len(pos):
        c = pos[int(rng.integers(len(pos)))]
        y0 = int(np.clip(c[0] - rng.integers(40, CROP - 40), 0, hh))
        x0 = int(np.clip(c[1] - rng.integers(40, CROP - 40), 0, ww))
    sl = (slice(y0, y0 + CROP), slice(x0, x0 + CROP))
    a, b = a[sl].astype(np.float32), b[sl].astype(np.float32)
    y, ig, bld = y[:, sl[0], sl[1]].copy(), ig[sl].copy(), bld[sl].astype(bool)
    if rng.random() < 0.6:
        add_objects(a, b, y, ig, bld, roofs, cuts, sun, rng)
    a = np.roll(a, tuple(int(x) for x in rng.integers(-2, 3, 2)), (0, 1))  # the photos never match exactly
    k, f = int(rng.integers(4)), rng.random() < 0.5
    x = []
    for img in (a, b):
        rgb = augment(np.ascontiguousarray(img[..., :3]), rng)
        nir = np.clip(img[..., 3:] * rng.uniform(0.85, 1.15), 0, 255)
        x.append((np.concatenate([rgb, nir], -1) - M4) / S4)
    xx = np.rot90(np.concatenate(x, -1), k)
    y, ig = np.rot90(y, k, (1, 2)), np.rot90(ig, k)
    if f:
        xx, y, ig = xx[:, ::-1], y[..., ::-1], ig[:, ::-1]
    return xx.transpose(2, 0, 1).astype(np.float32).copy(), y.copy(), ig.copy(), r is not None


def pair_model(init: Path | None) -> Any:
    import torch
    from segmentation_models_pytorch.base import SegmentationHead

    m = build_model(quiet=True)
    if init:
        m.load_state_dict(torch.load(init, map_location="cpu"))
    old = m.encoder.conv1
    new = torch.nn.Conv2d(8, 64, 7, 2, 3, bias=False)
    with torch.no_grad():
        new.weight.zero_()
        new.weight[:, :3] = old.weight / 2
        new.weight[:, 4:7] = old.weight / 2
    m.encoder.conv1 = new
    m.segmentation_head = SegmentationHead(16, len(OUT), kernel_size=3)
    head: Any = m.segmentation_head[0]
    torch.nn.init.constant_(head.bias, -4.0)
    return m


def train(fold: int, labels: Path, epochs: int, steps: int, bs: int) -> None:
    import torch
    import torch.nn.functional as F

    from sun import load_sun

    dev = device()
    lab = dev_labels(labels)
    vs = [v for v in load_views() if fold_of(v.parcel_id) != fold]
    data = [dict(np.load(CACHE / f"{v.key}.npz")) for v in vs]
    labs = [lab.get(v.key) for v in vs]
    roofs = Roofs(data, np.random.default_rng(fold))
    cuts = cutouts(data, labs)
    hot = [i for i, r in enumerate(labs) if r and r["verdict"] == "change"]
    quiet = [i for i, r in enumerate(labs) if not r or r["verdict"] == "none"]
    known = sum(r is not None for r in labs)
    print(f"pair fold {fold}: {len(data)} views, {known} with a dev label, {len(hot)} with a",
          f"change, cut-outs {[(n, sum(c[0] == n for c in cuts)) for n in OUT]}", flush=True)  # fmt: skip
    sun = load_sun()

    def batch_of(seed: int) -> tuple[Any, Any, Any, Any]:
        rng = np.random.default_rng(seed)
        pools = [hot if hot and rng.random() < 0.2 else quiet for _ in range(bs)]
        idx = [p[int(rng.integers(len(p)))] for p in pools]
        b = [crop_of(data[i], labs[i], roofs, cuts, sun, rng) for i in idx]
        x, y, ig, known = (torch.from_numpy(np.stack([np.asarray(s[i]) for s in b])) for i in range(4))
        return x, y, ig, known

    model = pair_model(WORK / f"weights/b_unet_fold{fold}.pt").to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=1e-3)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=5e-4, total_steps=epochs * steps, pct_start=0.1)
    scaler = torch.amp.GradScaler("mps", enabled=dev.type == "mps")
    batches = prefetch(batch_of, [(50 + fold) * 1_000_000 + i for i in range(epochs * steps)], 8)
    for ep in range(epochs):
        model.train()
        t0, tot = time.time(), 0.0
        for _ in range(steps):
            x, y, ig, known = next(batches)
            x, y, ig = x.to(dev), y.float().to(dev), ig.bool().to(dev)[:, None]
            with torch.autocast("mps", dtype=torch.float16, enabled=dev.type == "mps"):
                logit = model(x)
            logit = logit.float()
            keep = (~ig).expand_as(y)
            if ep >= 2:
                sure = (y < 0.5) & (torch.sigmoid(logit.detach()) > 0.9)
                keep = keep & ~(sure & ~known.to(dev)[:, None, None, None])
            kf = keep.float()
            bce = F.binary_cross_entropy_with_logits(logit, y, reduction="none") * kf * (1 + 2 * y)
            p = torch.sigmoid(logit) * kf
            inter, both = (p * y).sum((0, 2, 3)), (p + y * kf).sum((0, 2, 3))
            dice = 1 - (2 * inter + 10) / (both + 10)
            loss = 8 * bce.sum() / kf.sum().clamp(min=1) + 0.5 * dice.mean()
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
            tot += float(loss.detach())
        print(f"pair fold {fold} epoch {ep} loss {tot / steps:.4f} {time.time() - t0:.0f}s", flush=True)
        torch.save(model.state_dict(), WORK / f"weights/e_pair_fold{fold}.pt")


def predict_pair(model: Any, a: Arr, b: Arr, dev: Any, flips: int = 2) -> Arr:
    """(outputs, H, W) probabilities, mean over `flips` mirrored versions (1 or 2)."""
    import torch

    h, w = a.shape[:2]
    pad = ((0, -h % 32), (0, -w % 32), (0, 0))
    x = np.concatenate([(np.pad(t, pad, mode="reflect").astype(np.float32) - M4) / S4 for t in (a, b)], -1)
    xt = torch.from_numpy(x.transpose(2, 0, 1)[None].copy()).to(dev)
    with torch.no_grad(), torch.autocast("mps", dtype=torch.float16, enabled=dev.type == "mps"):
        p = torch.sigmoid(model(xt))
        if flips > 1:
            p = (p + torch.sigmoid(model(xt.flip(-1))).flip(-1)) / 2
    return p[0].float().cpu().numpy()[:, :h, :w]


def predict() -> None:
    import torch

    dev = device()
    PROB.mkdir(parents=True, exist_ok=True)
    times = []
    for fold in (0, 1):
        model = pair_model(None)
        model.load_state_dict(torch.load(WORK / f"weights/e_pair_fold{fold}.pt", map_location="cpu"))
        model = model.to(dev).eval()
        for v in load_views():
            if fold_of(v.parcel_id) != fold:
                continue
            d = np.load(CACHE / f"{v.key}.npz")
            t = time.perf_counter()
            p = predict_pair(model, d["a"], d["b"], dev)
            times.append(time.perf_counter() - t)
            np.savez_compressed(PROB / f"{v.key}.npz", p=(p * 255).astype(np.uint8))
    print(f"{len(times)} views, {np.mean(times):.3f} s per view (2x flip TTA, {dev})")


def detect(v: View, prob: Arr | None = None) -> list[dict[str, Any]]:
    p = np.load(PROB / f"{v.key}.npz")["p"].astype(np.float32) / 255 if prob is None else prob
    shape = (int(p.shape[1]), int(p.shape[2]))
    par = parcel_mask(v, shape)
    bld = np.zeros(shape, np.uint8)
    for q, year in outlines(v, shape):
        if year < 2024:
            cv2.fillPoly(bld, [np.round(q).astype(np.int32)], 1)
    main_before = bool((bld.astype(bool) & par).sum() * RES**2 >= 50)
    near = cv2.dilate(bld, np.ones((7, 7), np.uint8)).astype(bool)
    out = []
    for i, name in enumerate(OUT):
        n, lab = cv2.connectedComponents((p[i] > 0.08).astype(np.uint8))
        for j in range(1, n):
            blob = lab == j
            vals = np.sort(p[i][blob])
            top = float(vals[-max(10, len(vals) // 4) :].mean())
            m = blob & (p[i] > max(0.08, top / 2))  # the outline follows half of the peak: better sizes
            area = float(m.sum()) * RES**2
            ps = mask_polys(m, eps_px=1.0)
            if area < MIN_M2[name] or not ps:
                continue
            inside, on = float(par[m].mean()), float(near[m].mean())
            if name == "building":
                big = area >= 120 or (area >= 60 and not main_before)
                kind = "addition" if bool(near[m].any()) and area < 120 else "new_building" if big else "outbuilding"
            elif name == "flat":
                kind = "deck" if bool(near[m].any()) and area < 90 else "paving"
            else:
                kind = {"gone": "demolition", "site": "site_work"}.get(name, name)
            score = top * (0.25 + 0.75 * min(1.0, inside / 0.5))
            out.append(cand(kind, score, ps[0], shape, RES, area_px=float(m.sum()), inside=round(inside, 2),
                            old=round(on, 2)))  # fmt: skip
    return out


def change(out: str) -> None:
    rows, times = [], []
    for v in load_views():
        t = time.perf_counter()
        rows.append({"parcel_id": v.parcel_id, "view": v.view, "candidates": detect(v)})
        times.append(time.perf_counter() - t)
    write_jsonl(Path(out), rows)
    print(f"{len(rows)} views, objects {np.mean(times):.4f} CPU s per view")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["train", "predict", "change"])
    ap.add_argument("arg", nargs="?", default="0")
    ap.add_argument("--labels", type=Path, default=DATA / "labels/prelim_dev.jsonl")
    ap.add_argument("--epochs", type=int, default=6)
    ap.add_argument("--steps", type=int, default=300)
    ap.add_argument("--bs", type=int, default=12)
    a = ap.parse_args()
    if a.cmd == "train":
        train(int(a.arg), a.labels, a.epochs, a.steps, a.bs)
    elif a.cmd == "predict":
        predict()
    else:
        change(a.arg)


if __name__ == "__main__":
    main()
