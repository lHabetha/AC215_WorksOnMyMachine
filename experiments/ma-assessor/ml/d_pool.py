"""Approach D: a pool segmenter (open and covered pools), run on both flights and compared.

There are no pool labels in the base data, so the labels are weak:
- Open pools are found by colour and near infrared (turquoise, NIR very low, 8 to 160 m2, compact, not on a building,
  not part of a pond). A pool stays where it is: the same spot is also a positive in the OTHER flight when the ground
  there is not green (a covered or empty pool). This is where real covered pools come from.
- Drawn pools (`synth.py`: open water and five cover colours, with coping and paving) are pasted on 60 % of the crops.
- Unlabelled covered pools are common. Background pixels where the model is sure of a pool (p > 0.6, from epoch 2 on)
  are ignored instead of punished.
- Round 2 (self-training): spots where the round 1 model sees a pool in BOTH flights (mean p > 0.5, the object is
  compact and 10 to 160 m2) become positives. Each fold's labels come from the model that did not see that view.

The network is the building U-Net of `b_seg.py` with a fourth input (near infrared), started from its weights, so the
encoder already knows these pictures. Same 2-fold cross-fitting by parcel.

    python d_pool.py weak                       # WORK/d_weak.json: the seeds per view (as polygons)
    python d_pool.py train <fold> [--round 1|2]
    python d_pool.py predict [--round 1|2]      # WORK/d_prob/<key>.npz
    python d_pool.py pseudo                     # after predict --round 1: adds the round 2 positives
    python d_pool.py change <out.jsonl>
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from b_seg import CACHE, CROP, MEAN, RES, STD, augment, build_model, fold_of, prefetch
from common import WORK, View, cand, device, load_views, mask_polys, parcel_mask, write_jsonl
from synth import CLASSES, IGNORE, paste

PROB = WORK / "d_prob"
WEAK = WORK / "d_weak.json"
M4 = np.append(MEAN, 110.0).astype(np.float32)
S4 = np.append(STD, 55.0).astype(np.float32)
Polys = list[list[list[int]]]


def open_water(img: np.ndarray) -> np.ndarray:
    a = cv2.GaussianBlur(img, (0, 0), 0.7).astype(np.float32) + 1
    s = a[..., :3].sum(-1)
    ndvi = (a[..., 3] - a[..., 0]) / (a[..., 3] + a[..., 0])
    g, b, r = a[..., 1] / s, a[..., 2] / s, a[..., 0] / s
    return (b > 0.365) & (g > 0.33) & (r < 0.285) & (ndvi < 0.0) & (a[..., :3].max(-1) > 90)


def compact(m: np.ndarray, lo: float, hi: float) -> list[tuple[np.ndarray, float]]:
    """Components of lo..hi m2 that fill at least 60 % of their smallest rectangle, not longer than 5:1."""
    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    out = []
    for i in range(1, n):
        area = st[i, 4] * RES**2
        if not lo <= area <= hi:
            continue
        c = lab == i
        (_, (w, h), _) = cv2.minAreaRect(np.argwhere(c)[:, ::-1].astype(np.float32))
        w, h = w + 1, h + 1
        if st[i, 4] / (w * h) >= 0.6 and max(w, h) / min(w, h) < 5:
            out.append((c, float(area)))
    return out


def weak_one(v: View) -> tuple[str, dict[str, Polys]]:
    d = np.load(CACHE / f"{v.key}.npz")
    bld = cv2.dilate(d["bld"], np.ones((5, 5), np.uint8)).astype(bool)
    res: dict[str, Polys] = {"a": [], "b": [], "ig_a": [], "ig_b": []}
    for t, o in (("a", "b"), ("b", "a")):
        w = open_water(d[t])
        w = cv2.morphologyEx(w.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        x = d[o].astype(np.float32) + 1
        ndvi = (x[..., 3] - x[..., 0]) / (x[..., 3] + x[..., 0])
        for c, _ in compact(w, 8, 160):
            if bld[c].mean() > 0.3:
                continue
            c = cv2.dilate(c.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
            ps = [p.astype(int).tolist() for p in mask_polys(c, 0.7, 40)[:1]]
            res[t] += ps
            res[o if np.median(ndvi[c]) < 0.08 else f"ig_{o}"] += ps
    return v.key, res


def weak() -> None:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as ex:
        seeds = {k: r for k, r in ex.map(weak_one, load_views()) if any(r.values())}
    WEAK.write_text(json.dumps(seeds))
    print(
        f"{len(seeds)} views with open water seeds: 2023 {sum(len(r['a']) for r in seeds.values())},",
        f"2025 {sum(len(r['b']) for r in seeds.values())} (with the copies from the other flight)",
    )


def draw(shape: tuple[int, int], polys: Polys) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    for p in polys:
        cv2.fillPoly(m, [np.array(p, np.int32)], 1)
    return m


def crop_of(
    d: dict[str, np.ndarray], seeds: dict[str, Polys], sun: dict[str, dict[str, float]], rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = "a" if rng.random() < 0.5 else "b"
    img = d[t]
    h, w = img.shape[:2]
    y = draw((h, w), seeds.get(t, []))
    ig = draw((h, w), seeds.get(f"ig_{t}", []))
    ph, pw = max(0, CROP - h), max(0, CROP - w)
    img = np.pad(img, ((0, ph), (0, pw), (0, 0)), mode="reflect").astype(np.float32)
    y = np.pad(y, ((0, ph), (0, pw)))
    ig = np.pad(ig, ((0, ph), (0, pw)), constant_values=1)
    bld = np.pad(d["bld"], ((0, ph), (0, pw)), constant_values=1)
    y0, x0 = int(rng.integers(0, h + ph - CROP + 1)), int(rng.integers(0, w + pw - CROP + 1))
    pos = np.argwhere(y)
    if len(pos) and rng.random() < 0.8:
        c = pos[int(rng.integers(len(pos)))]
        y0 = int(np.clip(c[0] - rng.integers(40, CROP - 40), 0, h + ph - CROP))
        x0 = int(np.clip(c[1] - rng.integers(40, CROP - 40), 0, w + pw - CROP))
    sl = (slice(y0, y0 + CROP), slice(x0, x0 + CROP))
    img, y, ig, bld = img[sl].copy(), y[sl].copy(), ig[sl].copy(), bld[sl].astype(bool)
    if rng.random() < 0.6:
        lab = np.zeros_like(y)
        free = ~cv2.dilate((bld | y.astype(bool) | ig.astype(bool)).astype(np.uint8), np.ones((7, 7), np.uint8)).astype(
            bool
        )
        for _ in range(int(rng.integers(1, 4))):
            paste("pool" if rng.random() < 0.7 else "flat", img, img, lab, free, bld, None, sun, rng, RES)
        y |= (lab == CLASSES.index("pool")).astype(np.uint8)
        ig |= (lab == IGNORE).astype(np.uint8)
    k, f = int(rng.integers(4)), rng.random() < 0.5
    img, y, ig = np.rot90(img, k), np.rot90(y, k), np.rot90(ig, k)
    if f:
        img, y, ig = img[:, ::-1], y[:, ::-1], ig[:, ::-1]
    rgb = augment(np.ascontiguousarray(img[..., :3]), rng)
    nir = np.clip(img[..., 3:] * rng.uniform(0.8, 1.2) + rng.uniform(-10, 10), 0, 255)
    x = (np.concatenate([rgb, nir], -1) - M4) / S4
    return x.transpose(2, 0, 1).astype(np.float32), np.ascontiguousarray(y), np.ascontiguousarray(ig)


def pool_model(init: Path | None) -> Any:
    """The building U-Net with a fourth input channel. New input weights start at zero."""
    import torch

    m = build_model(quiet=True)
    if init and init.exists():
        m.load_state_dict(torch.load(init, map_location="cpu"))
    old = m.encoder.conv1
    new = torch.nn.Conv2d(4, 64, 7, 2, 3, bias=False)
    with torch.no_grad():
        new.weight.zero_()
        new.weight[:, :3] = old.weight
    m.encoder.conv1 = new
    if init:  # the building head must not start as the pool head
        torch.nn.init.zeros_(m.segmentation_head[0].weight)
        torch.nn.init.constant_(m.segmentation_head[0].bias, -4.0)
    return m


def train(fold: int, rnd: int, epochs: int, steps: int, bs: int) -> None:
    import torch
    import torch.nn.functional as F

    from sun import load_sun

    dev = device()
    seeds = json.loads((WEAK if rnd == 1 else WORK / "d_weak2.json").read_text())
    vs = [v for v in load_views() if fold_of(v.parcel_id) != fold]
    data = [(dict(np.load(CACHE / f"{v.key}.npz")), seeds.get(v.key, {})) for v in vs]
    hot = [i for i, (_, s) in enumerate(data) if s.get("a") or s.get("b")]
    print(f"fold {fold} round {rnd}: {len(data)} views, {len(hot)} with weak positives", flush=True)
    sun = load_sun()

    def batch_of(seed: int) -> tuple[Any, Any, Any]:
        rng = np.random.default_rng(seed)
        idx = [
            hot[int(rng.integers(len(hot)))] if hot and rng.random() < 0.35 else int(rng.integers(len(data)))
            for _ in range(bs)
        ]
        b = [crop_of(*data[i], sun, rng) for i in idx]
        x, y, ig = (torch.from_numpy(np.stack([s[i] for s in b])) for i in range(3))
        return x, y, ig

    model = pool_model(WORK / f"weights/b_unet_fold{fold}.pt").to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=4e-4, total_steps=epochs * steps, pct_start=0.1)
    scaler = torch.amp.GradScaler("mps", enabled=dev.type == "mps")
    batches = prefetch(batch_of, [(10 * rnd + fold) * 1_000_000 + i for i in range(epochs * steps)])
    for ep in range(epochs):
        model.train()
        t0, tot = time.time(), 0.0
        for _ in range(steps):
            x, y, ig = next(batches)
            x, y, ig = x.to(dev), y.float().to(dev)[:, None], ig.bool().to(dev)[:, None]
            with torch.autocast("mps", dtype=torch.float16, enabled=dev.type == "mps"):
                logit = model(x)
            logit = logit.float()
            keep = ~ig
            if ep >= 1:
                with torch.no_grad():
                    keep &= ~((y < 0.5) & (torch.sigmoid(logit) > 0.6))
            kf = keep.float() * (1 + 2 * y)
            bce = F.binary_cross_entropy_with_logits(logit, y, reduction="none")
            p = torch.sigmoid(logit) * keep
            dice = 1 - (2 * (p * y).sum() + 1) / (p.sum() + (y * keep).sum() + 1)
            loss = (bce * kf).sum() / kf.sum().clamp(min=1) * 4 + 0.5 * dice
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
            tot += float(loss.detach())
        print(f"pool fold {fold} epoch {ep} loss {tot / steps:.4f} {time.time() - t0:.0f}s", flush=True)
        torch.save(model.state_dict(), WORK / f"weights/d_unet_fold{fold}_r{rnd}.pt")


def predict(rnd: int) -> None:
    import torch

    from b_seg import predict_img

    dev = device()
    PROB.mkdir(parents=True, exist_ok=True)
    times = []
    for fold in (0, 1):
        model = pool_model(None)
        model.load_state_dict(torch.load(WORK / f"weights/d_unet_fold{fold}_r{rnd}.pt", map_location="cpu"))
        model = model.to(dev).eval()
        for v in load_views():
            if fold_of(v.parcel_id) != fold:
                continue
            d = np.load(CACHE / f"{v.key}.npz")
            t = time.perf_counter()
            pa, pb = (predict_img(model, d[k], dev, M4, S4) for k in ("a", "b"))
            times.append(time.perf_counter() - t)
            np.savez_compressed(PROB / f"{v.key}.npz", a=(pa * 255).astype(np.uint8), b=(pb * 255).astype(np.uint8))
    print(f"{len(times)} views, {np.mean(times):.3f} s per view (both years, 3x flip TTA, {dev})")


def pseudo() -> None:
    seeds = json.loads(WEAK.read_text())
    n = 0
    for v in load_views():
        d = np.load(PROB / f"{v.key}.npz")
        pa, pb = d["a"] / 255.0, d["b"] / 255.0
        k = np.ones((3, 3), np.uint8)
        both = (cv2.dilate(pa, k) + cv2.dilate(pb, k)) / 2
        m = (both > 0.5) & (np.minimum(cv2.dilate(pa, k), cv2.dilate(pb, k)) > 0.25)
        s = seeds.get(v.key, {"a": [], "b": [], "ig_a": [], "ig_b": []})
        had = draw(m.shape, s["a"] + s["b"]).astype(bool)
        for c, _ in compact(m, 10, 160):
            if had[c].mean() > 0.2:
                continue
            ps = [p.astype(int).tolist() for p in mask_polys(c, 0.7, 40)[:1]]
            s["a"] += ps
            s["b"] += ps
            n += 1
        if any(s.values()):
            seeds[v.key] = s
    (WORK / "d_weak2.json").write_text(json.dumps(seeds))
    print(f"{n} more pools seen in both flights; {len(seeds)} views with positives")


def detect(v: View) -> list[dict[str, Any]]:
    d = np.load(PROB / f"{v.key}.npz")
    pa, pb = d["a"].astype(np.float32) / 255, d["b"].astype(np.float32) / 255
    shape = pa.shape
    par = parcel_mask(v, shape)
    m = cv2.morphologyEx((pb > 0.15).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    out = []
    for i in range(1, n):
        area = st[i, 4] * RES**2
        if not 5 <= area <= 260:
            continue
        c = lab == i
        near = cv2.dilate(c.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)  # 0.6 m
        p_to = float(np.sort(pb[c])[c.sum() // 4 :].mean())
        p_from = float(np.percentile(pa[near], 70))
        was = float((pa[near] > 0.3).sum() / c.sum())  # share of the pool that was already there
        inside = float(par[c].mean())
        size = 1.0 if 12 <= area <= 130 else 0.6
        s = p_to * (1 - p_from) * (1 - 0.7 * min(was, 1)) * size * (0.25 + 0.75 * inside)
        ps = mask_polys(c, eps_px=1.0)
        if ps:
            out.append(
                cand(
                    "pool",
                    s,
                    ps[0],
                    shape,
                    RES,
                    area_px=float(c.sum()),
                    p_2025=round(p_to, 2),
                    p_2023=round(p_from, 2),
                    inside=round(inside, 2),
                )
            )
    return out


def change(out: str) -> None:
    rows, times = [], []
    for v in load_views():
        t = time.perf_counter()
        rows.append({"parcel_id": v.parcel_id, "view": v.view, "candidates": detect(v)})
        times.append(time.perf_counter() - t)
    write_jsonl(Path(out), rows)
    print(f"{len(rows)} views, comparison {np.mean(times):.4f} CPU s per view")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["weak", "train", "predict", "pseudo", "change"])
    ap.add_argument("arg", nargs="?", default="0")
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--steps", type=int, default=160)
    ap.add_argument("--bs", type=int, default=12)
    a = ap.parse_args()
    if a.cmd == "weak":
        weak()
    elif a.cmd == "train":
        train(int(a.arg), a.round, a.epochs, a.steps, a.bs)
    elif a.cmd == "predict":
        predict(a.round)
    elif a.cmd == "pseudo":
        pseudo()
    else:
        change(a.arg)


if __name__ == "__main__":
    main()
