"""Approach B, step 1: a building segmenter fine-tuned on MassGIS outlines, run on both flights.

Model: U-Net (segmentation_models_pytorch) with a ResNet-34 encoder initialised from timm `resnet34.a1_in1k`
(Apache-2.0). Pictures are resampled to 0.30 m. Training pictures come from BOTH flights (2023 and 2025, chosen at
random per sample), so the model does not learn one flight's look; flips, 90 degree turns (shadows point everywhere),
colour jitter, blur and sharpening do the rest.

The outlines are noisy labels, handled like this:
- Most outlines were drawn from 2011/12 photos and are shifted by roof lean: a 0.9 m band around every outline edge is
  ignored (no loss).
- An outline drawn from a photo newer than the picture (SOURCEDATE >= 2024 on a 2023 picture) may not exist yet: its
  area is ignored on 2023 pictures.
- Buildings built after the outline was drawn are missing, buildings torn down are still there: from epoch 3 on,
  pixels where the model strongly disagrees with the outline (p > 0.92 on background, p < 0.08 on building) are ignored.
- 2-fold cross-fitting by parcel: each view is predicted by the model that did not see its outlines. (The outlines are
  not the evaluation labels; this keeps the scores honest anyway.)

    python b_seg.py cache                     # RGBN and masks at 0.30 m -> WORK/b_cache/<key>.npz
    python b_seg.py train <fold 0|1> [--epochs 8]
    python b_seg.py predict                   # both folds -> WORK/b_prob/<key>.npz (p2023, p2025 as uint8)
"""

from __future__ import annotations

import argparse
import hashlib
import time
from collections import deque
from collections.abc import Callable, Iterator
from typing import Any

import cv2
import numpy as np

from common import WORK, View, _structures, device, load_views, outlines, read_pair

RES = 0.30
CACHE = WORK / "b_cache"
PROB = WORK / "b_prob"
CROP = 320
ENC_WEIGHTS = WORK / "weights/resnet34_a1.safetensors"


def fold_of(parcel_id: str) -> int:
    return hashlib.md5(parcel_id.encode()).digest()[0] % 2


def rasterise(v: View, shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(building, ignore for 2023, ignore for 2025) at the given shape."""
    bld = np.zeros(shape, np.uint8)
    edge = np.zeros(shape, np.uint8)
    new = np.zeros(shape, np.uint8)
    band = max(1, round(0.9 / RES))
    for p, year in outlines(v, shape):
        q = [np.round(p * 8).astype(np.int32)]
        cv2.fillPoly(bld, q, 1, cv2.LINE_8, 3)
        cv2.polylines(edge, q, True, 1, 2 * band + 1, cv2.LINE_8, 3)
        if year >= 2024:
            cv2.fillPoly(new, q, 1, cv2.LINE_8, 3)
    new = cv2.dilate(new, np.ones((2 * band + 1,) * 2, np.uint8))
    return bld, np.maximum(edge, new), edge


def cache() -> None:
    from concurrent.futures import ThreadPoolExecutor

    CACHE.mkdir(parents=True, exist_ok=True)
    vs = load_views()
    _structures().sindex  # noqa: B018  (built once, before the threads)
    with ThreadPoolExecutor(8) as ex:
        n = sum(ex.map(cache_one, vs))
    print(f"{n} of {len(vs)} views cached")


def cache_one(v: View) -> bool:
    f = CACHE / f"{v.key}.npz"
    if f.exists():
        return False
    a, b = read_pair(v)
    k = v.m_per_px / RES
    size = (max(32, round(a.shape[1] * k)), max(32, round(a.shape[0] * k)))
    a3 = cv2.resize(a, size, interpolation=cv2.INTER_AREA)
    b3 = cv2.resize(b, size, interpolation=cv2.INTER_AREA)
    bld, ig_a, ig_b = rasterise(v, (size[1], size[0]))
    np.savez(f, a=a3, b=b3, bld=bld, ig_a=ig_a, ig_b=ig_b)
    return True


def build_model(quiet: bool = False) -> Any:
    import segmentation_models_pytorch as smp
    import torch
    from safetensors.torch import load_file

    m = smp.Unet("resnet34", encoder_weights=None, classes=1)
    if ENC_WEIGHTS.exists() and not quiet:
        sd = {k: v for k, v in load_file(str(ENC_WEIGHTS)).items() if not k.startswith("fc.")}
        missing, unexpected = torch.nn.Module.load_state_dict(m.encoder, sd, strict=False)
        print(f"encoder weights loaded: {len(sd)} tensors, missing {len(missing)}, unexpected {len(unexpected)}")
    torch.manual_seed(0)
    return m


MEAN = np.array([0.485, 0.456, 0.406], np.float32) * 255
STD = np.array([0.229, 0.224, 0.225], np.float32) * 255


def augment(img: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    x = img.astype(np.float32)
    x = x * rng.uniform(0.8, 1.2, 3) + rng.uniform(-15, 15, 3)  # per-channel gain and offset
    g = rng.uniform(0.75, 1.3)
    x = 255 * (np.clip(x, 0, 255) / 255) ** g
    r = rng.random()
    if r < 0.3:
        x = cv2.GaussianBlur(x, (0, 0), rng.uniform(0.5, 1.3))  # 2023 is softer
    elif r < 0.45:
        x = cv2.addWeighted(x, 1.6, cv2.GaussianBlur(x, (0, 0), 1.0), -0.6, 0)
    return np.clip(x, 0, 255)


def sample(d: dict[str, np.ndarray], rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = "a" if rng.random() < 0.5 else "b"
    img, y, ig = d[t][..., :3], d["bld"], d[f"ig_{t}"]
    s = rng.uniform(0.85, 1.2)
    if abs(s - 1) > 0.02:
        sz = (max(8, round(img.shape[1] * s)), max(8, round(img.shape[0] * s)))
        img = cv2.resize(img, sz, interpolation=cv2.INTER_LINEAR)
        y = cv2.resize(y, sz, interpolation=cv2.INTER_NEAREST)
        ig = cv2.resize(ig, sz, interpolation=cv2.INTER_NEAREST)
    h, w = y.shape
    ph, pw = max(0, CROP - h), max(0, CROP - w)
    if ph or pw:
        img = np.pad(img, ((0, ph), (0, pw), (0, 0)), mode="reflect")
        y = np.pad(y, ((0, ph), (0, pw)))
        ig = np.pad(ig, ((0, ph), (0, pw)), constant_values=1)
        h, w = y.shape
    y0, x0 = rng.integers(0, h - CROP + 1), rng.integers(0, w - CROP + 1)
    img, y, ig = (
        img[y0 : y0 + CROP, x0 : x0 + CROP],
        y[y0 : y0 + CROP, x0 : x0 + CROP],
        ig[y0 : y0 + CROP, x0 : x0 + CROP],
    )
    k = int(rng.integers(0, 4))
    img, y, ig = np.rot90(img, k), np.rot90(y, k), np.rot90(ig, k)
    if rng.random() < 0.5:
        img, y, ig = img[:, ::-1], y[:, ::-1], ig[:, ::-1]
    img = (augment(np.ascontiguousarray(img), rng) - MEAN) / STD
    return img.transpose(2, 0, 1).astype(np.float32), np.ascontiguousarray(y), np.ascontiguousarray(ig)


def prefetch(fn: Callable[[int], Any], seeds: list[int], workers: int = 6) -> Iterator[Any]:
    """fn(seed) for every seed, in order, computed a few batches ahead by threads."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(workers) as ex:
        q = deque(ex.submit(fn, s) for s in seeds[: 2 * workers])
        for s in seeds[2 * workers :]:
            yield q.popleft().result()
            q.append(ex.submit(fn, s))
        while q:
            yield q.popleft().result()


def train(fold: int, epochs: int, steps: int, bs: int) -> None:
    import torch
    import torch.nn.functional as F

    dev = device()
    vs = [v for v in load_views() if fold_of(v.parcel_id) != fold]
    data = [dict(np.load(CACHE / f"{v.key}.npz")) for v in vs]
    print(f"fold {fold}: training on {len(data)} views", flush=True)
    model = build_model().to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=5e-4, total_steps=epochs * steps, pct_start=0.1)
    scaler = torch.amp.GradScaler("mps", enabled=dev.type == "mps")

    def batch_of(seed: int) -> tuple[Any, Any, Any]:
        rng = np.random.default_rng(seed)
        b = [sample(data[int(rng.integers(len(data)))], rng) for _ in range(bs)]
        x, y, ig = (torch.from_numpy(np.stack([s[i] for s in b])) for i in range(3))
        return x, y, ig

    batches = prefetch(batch_of, [fold * 1_000_000 + i for i in range(epochs * steps)])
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
            if ep >= 2:  # noisy outlines: ignore confident disagreement (missing or demolished buildings)
                with torch.no_grad():
                    p = torch.sigmoid(logit)
                    keep &= ~(((y < 0.5) & (p > 0.92)) | ((y > 0.5) & (p < 0.08)))
            bce = F.binary_cross_entropy_with_logits(logit, y, reduction="none")
            kf = keep.float()
            loss_bce = (bce * kf).sum() / kf.sum().clamp(min=1)
            p = torch.sigmoid(logit) * kf
            dice = 1 - (2 * (p * y).sum() + 1) / (p.sum() + (y * kf).sum() + 1)
            loss = loss_bce + 0.5 * dice
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
            tot += float(loss.detach())
        print(f"fold {fold} epoch {ep} loss {tot / steps:.4f} {time.time() - t0:.0f}s", flush=True)
        torch.save(model.state_dict(), WORK / f"weights/b_unet_fold{fold}.pt")


def predict_img(model: Any, img: np.ndarray, dev: Any, mean: np.ndarray = MEAN, std: np.ndarray = STD) -> np.ndarray:
    """Probability map, with flip test-time augmentation; pads to a multiple of 32."""
    import torch

    h, w = img.shape[:2]
    H, W = (h + 31) // 32 * 32, (w + 31) // 32 * 32
    x = np.pad(img, ((0, H - h), (0, W - w), (0, 0)), mode="reflect").astype(np.float32)
    x = torch.from_numpy(((x - mean) / std).transpose(2, 0, 1)[None].copy()).to(dev)
    with torch.no_grad(), torch.autocast("mps", dtype=torch.float16, enabled=dev.type == "mps"):
        p = torch.sigmoid(model(x)) + torch.sigmoid(model(x.flip(-1))).flip(-1)
        p = p + torch.sigmoid(model(x.flip(-2))).flip(-2)
    return (p[0, 0].float() / 3).cpu().numpy()[:h, :w]


def predict(limit: int = 0) -> None:
    import torch

    dev = device()
    PROB.mkdir(parents=True, exist_ok=True)
    vs = load_views()
    vs = vs[:limit] if limit else vs
    times = []
    for fold in (0, 1):
        model = build_model()
        model.load_state_dict(torch.load(WORK / f"weights/b_unet_fold{fold}.pt", map_location="cpu"))
        model = model.to(dev).eval()
        for v in vs:
            if fold_of(v.parcel_id) != fold:
                continue
            d = np.load(CACHE / f"{v.key}.npz")
            t = time.perf_counter()
            pa, pb = predict_img(model, d["a"][..., :3], dev), predict_img(model, d["b"][..., :3], dev)
            times.append(time.perf_counter() - t)
            np.savez_compressed(PROB / f"{v.key}.npz", a=(pa * 255).astype(np.uint8), b=(pb * 255).astype(np.uint8))
    print(f"{len(times)} views, {np.mean(times):.3f} s per view (both years, 3x flip TTA, {dev})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["cache", "train", "predict"])
    ap.add_argument("fold", nargs="?", type=int, default=0)
    ap.add_argument("--epochs", type=int, default=8)
    ap.add_argument("--steps", type=int, default=230)
    ap.add_argument("--bs", type=int, default=12)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    (WORK / "weights").mkdir(parents=True, exist_ok=True)
    if a.cmd == "cache":
        cache()
    elif a.cmd == "train":
        train(a.fold, a.epochs, a.steps, a.bs)
    else:
        predict(a.limit)


if __name__ == "__main__":
    main()
