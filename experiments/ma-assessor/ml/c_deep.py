"""Approach C: frozen DINOv2 dense features on both photos, compared with a local search for roof lean.

Model: DINOv2 ViT-S/14 (`facebook/dinov2-small`, Apache-2.0: a paid product may use it), frozen. Each photo is fed
at 0.15 m, so one patch token covers 2.1 m. Steps per view:
1. Patch features of 2023 and 2025, each L2-normalised after removing that flight's mean feature (measured on 200
   views: the flights differ in sun, softness and colour, and the mean takes much of that out).
2. Distance per patch = 1 - cosine to the BEST of the 3 x 3 neighbouring patches of the other flight (lean and offset
   up to ~2 m), taken in both directions, the smaller wins.
3. Shadow handling: the sun stood on opposite sides, so a patch that is dark in either flight gets its distance
   scaled down (x 0.6) unless its NDVI also changed.
4. `c0` (no training): blobs of high distance inside the parcel, kind `other`, score from the distance and size.
5. `c` (small head): a logistic head per patch on [features 2023, best-matching features 2025, |difference|, distance,
   shadow shares] trained ONLY on synthetic changes (`synth.py`: pasted roofs with shadows, pools, decks, paving,
   removed buildings, sand) on views of one fold, so the classes give the kind.

    python c_deep.py stats                       # flight means -> WORK/c_stats.npz
    python c_deep.py synth [--n 1200]            # synthetic training patches -> WORK/c_synth.npz
    python c_deep.py fit                         # head -> WORK/weights/c_head.npz
    python c_deep.py run <out_c0.jsonl> <out_c.jsonl>
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from common import WORK, View, cand, device, load_views, mask_polys, outlines, parcel_mask, read_pair, write_jsonl

P = 14
W_DIR = WORK / "weights"
MEAN = np.array([0.485, 0.456, 0.406], np.float32) * 255
STD = np.array([0.229, 0.224, 0.225], np.float32) * 255
_MODEL: dict[str, Any] = {}


def model() -> Any:
    if "m" not in _MODEL:
        import torch
        from transformers import Dinov2Model

        loaded: Any = Dinov2Model.from_pretrained(str(W_DIR / "dinov2-small"), output_loading_info=True)
        m, info = loaded
        if info["missing_keys"]:
            raise RuntimeError(f"DINOv2 weights did not load: {sorted(info['missing_keys'])[:5]}")
        _MODEL["m"] = m.to(device()).eval()
        _MODEL["torch"] = torch
    return _MODEL["m"]


def features(img: np.ndarray) -> np.ndarray:
    """(h/14, w/14, 384) patch features of an RGB(N) picture (cropped to a multiple of 14)."""
    torch = _MODEL.get("torch") or __import__("torch")
    m = model()
    h, w = img.shape[0] // P * P, img.shape[1] // P * P
    x = (img[:h, :w, :3].astype(np.float32) - MEAN) / STD
    t = torch.from_numpy(x.transpose(2, 0, 1)[None].copy()).to(device())
    with torch.no_grad(), torch.autocast("mps", dtype=torch.float16, enabled=device().type == "mps"):
        o = m(pixel_values=t).last_hidden_state[0, 1:]
    return o.float().cpu().numpy().reshape(h // P, w // P, -1)


def pool(m: np.ndarray, gh: int, gw: int) -> np.ndarray:
    """Share of each patch covered by a boolean pixel mask."""
    return cv2.resize(m[: gh * P, : gw * P].astype(np.float32), (gw, gh), interpolation=cv2.INTER_AREA)


def norm(f: np.ndarray, mu: np.ndarray) -> np.ndarray:
    g = f - mu
    return g / np.maximum(np.linalg.norm(g, axis=-1, keepdims=True), 1e-6)


def best_match(fa: np.ndarray, fb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per patch of fb: (1 - best cosine to fa in a 3 x 3 window, the matching fa feature)."""
    gh, gw, _ = fa.shape
    pad = np.pad(fa, ((1, 1), (1, 1), (0, 0)), mode="edge")
    best = np.full((gh, gw), -2.0, np.float32)
    match = np.zeros_like(fa)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            s = pad[1 + dy : 1 + dy + gh, 1 + dx : 1 + dx + gw]
            c = (s * fb).sum(-1)
            k = c > best
            best[k] = c[k]
            match[k] = s[k]
    return 1 - best, match


def shadow_dark(img: np.ndarray) -> np.ndarray:
    v = img[..., :3].max(-1).astype(np.float32)
    lo, hi = np.percentile(v, [2, 98])
    return (v - lo) / max(hi - lo, 1) < 0.27


def ndvi(img: np.ndarray) -> np.ndarray:
    a = img.astype(np.float32) + 1
    return (a[..., 3] - a[..., 0]) / (a[..., 3] + a[..., 0])


def pair_feats(a: np.ndarray, b: np.ndarray, mu: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    fa, fb = norm(features(a), mu["a"]), norm(features(b), mu["b"])
    gh, gw = min(fa.shape[0], fb.shape[0]), min(fa.shape[1], fb.shape[1])
    fa, fb = fa[:gh, :gw], fb[:gh, :gw]
    d_ba, ma = best_match(fa, fb)  # each 2025 patch against nearby 2023
    d_ab, _ = best_match(fb, fa)
    d = np.minimum(d_ba, d_ab)
    sa, sb = pool(shadow_dark(a), gh, gw), pool(shadow_dark(b), gh, gw)
    dn = np.abs(pool(ndvi(b), gh, gw) - pool(ndvi(a), gh, gw))
    dark = np.maximum(sa, sb)
    d_adj = d * np.where((dark > 0.5) & (dn < 0.15), 0.6, 1.0)
    x = np.concatenate([ma, fb, np.abs(fb - ma), np.stack([d, d_adj, sa, sb, dn], -1)], -1)
    return {"d": d_adj, "x": x.astype(np.float32), "gh": np.array(gh), "gw": np.array(gw)}


def stats(n: int = 200) -> None:
    vs = load_views()
    rng = np.random.default_rng(3)
    acc = {"a": [], "b": []}
    for v in [vs[i] for i in rng.choice(len(vs), min(n, len(vs)), replace=False)]:
        a, b = read_pair(v)
        acc["a"].append(features(a).reshape(-1, 384).mean(0))
        acc["b"].append(features(b).reshape(-1, 384).mean(0))
    np.savez(WORK / "c_stats.npz", a=np.mean(acc["a"], 0), b=np.mean(acc["b"], 0))
    print(
        "flight means saved; cosine between them:",
        float(np.dot(*[np.mean(acc[t], 0) / np.linalg.norm(np.mean(acc[t], 0)) for t in "ab"])),
    )


def synth(n: int) -> None:
    """Patch samples from synthetic pairs (views of fold 0 only, so fold 1 stays clean for a sanity check)."""
    from b_seg import fold_of
    from sun import load_sun
    from synth import CLASSES, IGNORE, Donors, make

    rng = np.random.default_rng(7)
    vs = [v for v in load_views() if fold_of(v.parcel_id) == 0]
    donors = Donors(vs, 150, rng)
    sun = load_sun()
    mu = dict(np.load(WORK / "c_stats.npz"))
    xs, ys = [], []
    for v in [vs[i] for i in rng.choice(len(vs), min(n, len(vs)), replace=False)]:
        a, b, lab, par = make(v, donors, sun, rng, p_clean=0.25)
        f = pair_feats(a.astype(np.uint8), b.astype(np.uint8), mu)
        gh, gw = int(f["gh"]), int(f["gw"])
        ok = pool((lab != IGNORE) & par, gh, gw) > 0.7
        cls = np.zeros((gh, gw), np.int64)
        for k in range(1, len(CLASSES)):
            cls[pool(lab == k, gh, gw) > 0.35] = k
        x = f["x"][ok]
        y = cls[ok]
        keep = (y > 0) | (rng.random(len(y)) < 0.15)  # most patches are unchanged: keep a sample
        xs.append(x[keep].astype(np.float16))
        ys.append(y[keep])
    np.savez(WORK / "c_synth.npz", x=np.concatenate(xs), y=np.concatenate(ys))
    print(f"{sum(len(y) for y in ys)} patches, class counts {np.bincount(np.concatenate(ys)).tolist()}")


def fit() -> None:
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import train_test_split

    d = np.load(WORK / "c_synth.npz")
    x, y = d["x"].astype(np.float32), d["y"]
    xt, xv, yt, yv = train_test_split(x, y, test_size=0.2, random_state=0, stratify=y)
    clf = LogisticRegression(C=0.05, max_iter=400, class_weight="balanced")
    clf.fit(xt, yt)
    p = clf.predict_proba(xv)
    from sklearn.metrics import roc_auc_score

    print("held-out synthetic AUC change vs none:", round(roc_auc_score(yv > 0, 1 - p[:, 0]), 3))
    if list(clf.classes_) != list(range(6)):
        raise RuntimeError(f"the synthetic set lacks a class: {clf.classes_}")
    np.savez(W_DIR / "c_head.npz", coef=clf.coef_, intercept=clf.intercept_, classes=clf.classes_)


def head_proba(x: np.ndarray, h: dict[str, np.ndarray]) -> np.ndarray:
    z = x @ h["coef"].T + h["intercept"]
    z -= z.max(-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(-1, keepdims=True)


def blobs_to_cands(
    score: np.ndarray, kind_of: Any, v: View, shape: tuple[int, int], thr: float
) -> list[dict[str, Any]]:
    """Patch score map -> candidates (blobs above thr, plus the single best patch so the list is never empty)."""
    gh, gw = score.shape
    par = pool(parcel_mask(v, shape), gh, gw)
    s = score * np.clip(par * 1.5, 0.2, 1.0)
    out = []
    m = (s > thr).astype(np.uint8)
    n, lab = cv2.connectedComponents(m)
    comps = [lab == i for i in range(1, n)]
    if not comps:
        i = np.unravel_index(int(np.argmax(s)), s.shape)
        c = np.zeros_like(m, bool)
        c[i] = True
        comps = [c]
    for c in comps[:15]:
        up = cv2.resize(c.astype(np.uint8), (gw * P, gh * P), interpolation=cv2.INTER_NEAREST)
        up = np.pad(up, ((0, shape[0] - gh * P), (0, shape[1] - gw * P)))
        ps = mask_polys(up, eps_px=3.0)
        if not ps:
            continue
        kind = kind_of(c, up)
        sc = float(np.sort(s[c])[-3:].mean())
        out.append(
            cand(kind, sc, ps[0], shape, v.m_per_px, area_px=float(up.sum()), inside=round(float(par[c].mean()), 2))
        )
    return out


def run(out0: str, out1: str) -> None:
    from synth import CLASSES

    mu = dict(np.load(WORK / "c_stats.npz"))
    head = dict(np.load(W_DIR / "c_head.npz"))
    r0, r1, times = [], [], []
    for v in load_views():
        a, b = read_pair(v)
        t = time.perf_counter()
        f = pair_feats(a, b, mu)
        gh, gw = int(f["gh"]), int(f["gw"])
        shape = a.shape[:2]
        mpp = v.m_per_px
        c0 = blobs_to_cands(np.clip((f["d"] - 0.25) / 0.5, 0, 1), lambda c, up: "other", v, shape, 0.3)
        pr = head_proba(f["x"].reshape(gh * gw, -1), head).reshape(gh, gw, -1)
        bld = np.zeros(shape, np.uint8)
        for p, _ in outlines(v, shape):
            cv2.fillPoly(bld, [np.round(p).astype(np.int32)], 1)
        bld_d = cv2.dilate(bld, np.ones((15, 15), np.uint8)).astype(bool)
        main_before = bld.astype(bool).sum() * mpp**2 >= 50

        def kind_of(
            c: np.ndarray,
            up: np.ndarray,
            pr: np.ndarray = pr,
            bld_d: np.ndarray = bld_d,
            main_before: bool = main_before,
            mpp: float = mpp,
        ) -> str:
            k = CLASSES[int(np.argmax(pr[c][:, 1:].mean(0))) + 1]
            area = float(up.sum()) * mpp**2
            on = float(bld_d[up.astype(bool)].mean())
            if k == "building":
                if on > 0.4:
                    return "addition"
                return "new_building" if (not main_before and area >= 50) or area >= 150 else "outbuilding"
            if k == "flat":
                return "deck" if on > 0.15 and area < 60 else "paving"
            return {"pool": "pool", "gone": "demolition", "site": "site_work"}.get(k, "other")

        c1 = blobs_to_cands(1 - pr[..., 0], kind_of, v, shape, 0.5)
        times.append(time.perf_counter() - t)
        r0.append({"parcel_id": v.parcel_id, "view": v.view, "candidates": c0})
        r1.append({"parcel_id": v.parcel_id, "view": v.view, "candidates": c1})
    write_jsonl(Path(out0), r0)
    write_jsonl(Path(out1), r1)
    print(f"{len(r0)} views, {np.mean(times):.3f} s per view ({device()})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["stats", "synth", "fit", "run"])
    ap.add_argument("outs", nargs="*")
    ap.add_argument("--n", type=int, default=1200)
    a = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    if a.cmd == "stats":
        stats()
    elif a.cmd == "synth":
        synth(a.n)
    elif a.cmd == "fit":
        fit()
    else:
        run(*a.outs)


if __name__ == "__main__":
    main()
