"""Atlas P2: query methods M1-M6 + M2b for a batch of concepts at one level, exact search on TEST tiles, metrics.

    python -m c10.atlasp2 --level 40 --batch 0 --size 24

Methods (vectors are unit; M4 is a union of prototypes, a cell's score = its max over them):
M1 single seed: the representative-point cell of each of N_SEEDS random TRAIN objects (polygons; points only for
   point-dominated concepts; for raster concepts random TRAIN samples), each searched separately.
M2 mean of the first 5 seeds.  M2b mean of 20 and of 50 random TRAIN objects' seed cells.
M3 centroid: normalised mean of all TRAIN positive samples (POINT RULE, atlascore.train_rows).
M4 k-means within the TRAIN positives (k = 4 and 8, cosine), max over prototypes.
M5 linear probe (atlascore.fit_probe): TRAIN positives vs N_NEG TRAIN background cells that are not positives,
   C in C_GRID chosen by AP on VAL positives vs VAL background.
M6 M5 + 2 rounds of hard negatives: the HARD_N highest-scoring non-positive cells of the whole TRAIN background
   sample (5-10M cells) are added to the negatives and the probe refitted (a sample of the TRAIN tiles, not an
   exhaustive TRAIN search: documented deviation).
For mixed concepts (POLY_VS_ALL of them, point share 0.2-0.8) M3 and M5 are also trained on all objects (_all).
Output DATA/results/p2/l{L}/<concept>.json (one row per method / seed) + queries, uploaded.
"""

import argparse
import json
import time

import numpy as np
from scipy.cluster.vq import kmeans2

from c10.atlascore import (C_GRID, N_NEG, TOPK, Truth, ap_score, background, concepts, evaluate, fit_probe, gather,
                           landcover_ap, positives, tiles_of, train_rows, unit, write_result)
from c10.common import DATA, log, upload

N_SEEDS = 20
HARD_N = 2000
POLY_VS_ALL = 5


def seed_vectors(c: dict, pos, level: int, rng: np.random.Generator) -> tuple[np.ndarray, list]:
    """Unit vectors of N_SEEDS + 50 random TRAIN objects' seed cells (valid ones), and their object ids."""
    tr = train_rows(c, pos)
    if c["source"] in ("cdl", "nlcd"):
        rows = tr.sample(n=min(len(tr), 200), random_state=int(rng.integers(1 << 30)))
    else:
        rows = tr[tr["rep"]]
        rows = rows.sample(n=min(len(rows), 200), random_state=int(rng.integers(1 << 30)))
    v, ok = gather(level, rows[f"id{level}"].to_numpy())
    return unit(v[ok])[: N_SEEDS + 50], rows["obj"].to_numpy()[ok][: N_SEEDS + 50].tolist()


_KEEP: dict = {}


def not_positive(c: dict, truth: Truth, level: int, split: str) -> np.ndarray:
    """Background cells of a level / split that are not positives of the concept (cached per concept)."""
    k = (c["id"], level, split)
    if k not in _KEEP:
        bg = background(level, split)
        _KEEP[k] = ~truth.point_positive(bg["ax"].astype(np.float64), bg["ay"].astype(np.float64))
    return _KEEP[k]


def side_mask(ids: np.ndarray, side: str | None) -> np.ndarray:
    """Cells (internal ids) whose tile lies on a transfer side (east / west of -100 deg); all when side is None."""
    if side is None:
        return np.ones(len(ids), bool)
    if "sides" not in _G:
        tiles = json.loads((DATA / "labels" / "splits.json").read_text())["tiles"]
        _G["sides"] = np.array([t["side"] for t in tiles])
    t = np.where(ids >= 0, ids >> 32, 0)
    return (ids >= 0) & (_G["sides"][t] == side)


def negatives(c: dict, truth: Truth, level: int, split: str, n: int, rng: np.random.Generator,
              side: str | None = None) -> tuple[np.ndarray, np.ndarray]:
    bg = background(level, split)
    idx = np.flatnonzero(not_positive(c, truth, level, split) & side_mask(bg["ids"], side))
    pick = np.sort(rng.choice(idx, size=min(n, len(idx)), replace=False)) if n else idx
    return unit(bg["vec"][pick]), pick


def probe(c: dict, truth: Truth, pos, level: int, rng: np.random.Generator, all_objects: bool = False,
          side: str | None = None, hard: bool = True) -> dict:
    tr = train_rows(c, pos, "train", all_objects)
    tr = tr[side_mask(tr[f"id{level}"].to_numpy(), side)]
    va = train_rows(c, pos, "val", True)
    vp, okp = gather(level, tr[f"id{level}"].to_numpy())
    xp = unit(vp[okp])
    if len(xp) < 10:
        raise ValueError("fewer than 10 training positives")
    xn, _ = negatives(c, truth, level, "train", N_NEG, rng, side)
    vv, okv = gather(level, va[f"id{level}"].to_numpy())
    xvp = unit(vv[okv])
    xvn, _ = negatives(c, truth, level, "val", 100_000, rng)
    best = None
    for C in C_GRID:
        w = fit_probe(xp, xn, C)
        ap = ap_score(np.r_[xvp @ w, xvn @ w], np.r_[np.ones(len(xvp), bool), np.zeros(len(xvn), bool)]) if len(xvp) else None
        if best is None or (ap or 0) > (best[1] or 0):
            best = (C, ap, w)
    out = {"M5": best[2], "C": best[0], "val_ap": best[1], "n_pos": len(xp)}
    if hard and not all_objects:  # M6: hard negatives from the whole TRAIN background sample
        pool, pool_idx = negatives(c, truth, level, "train", 0, rng, side)
        w = best[2]
        hard = []
        for _ in range(2):
            s = pool @ w
            top = np.argpartition(-s, HARD_N)[:HARD_N]
            hard.append(pool[top])
            w = fit_probe(xp, np.vstack([xn, *hard]), best[0])
        out["M6"] = w
    return out


def queries(c: dict, level: int, rng: np.random.Generator, only: tuple | None = None,
            side: str | None = None) -> tuple[list[dict], np.ndarray, Truth]:
    """only: restrict to these methods (P5 levels: M3, M5, M6); side: train on one transfer side (P5 transfer)."""
    pos = positives(c)
    if side is not None:
        pos = pos[(pos["split"] != "train") | side_mask(pos[f"id{level}"].to_numpy(), side)]
    truth = Truth(c)
    meta, vecs = [], []

    def add(method: str, v: np.ndarray, **kw: object) -> None:
        if only is not None and method not in only:
            return
        meta.append({"method": method, **kw})
        vecs.append(v / np.linalg.norm(v))

    seeds, seed_objs = seed_vectors(c, pos, level, rng)
    for i, v in enumerate(seeds[:N_SEEDS]):
        add("M1", v, seed=i, obj=int(seed_objs[i]))
    if len(seeds) >= 5:
        add("M2", seeds[:5].mean(0))
    for n in (20, 50):
        if len(seeds) >= n:
            add(f"M2b_{n}", seeds[:n].mean(0))
    tr = train_rows(c, pos)
    v, ok = gather(level, tr[f"id{level}"].to_numpy())
    xp = unit(v[ok])
    if len(xp):
        add("M3", xp.mean(0))
        for k in (4, 8):
            if len(xp) >= 4 * k:
                cents, _ = kmeans2(xp, k, seed=int(rng.integers(1 << 30)), minit="++")
                for j, cv in enumerate(cents):
                    add(f"M4_k{k}", cv, proto=j)
    if len(xp) >= 10 and (only is None or "M5" in only or "M6" in only):
        try:
            pr = probe(c, truth, pos, level, rng, side=side, hard=only is None or "M6" in only)
        except ValueError as e:  # too few positives after the side / point filters: no probe for this concept
            log("no probe", id=c["id"], level=level, error=str(e))
            pr = None
        if pr is not None:
            add("M5", pr["M5"], C=pr["C"], val_ap=pr["val_ap"], n_pos=pr["n_pos"])
            if "M6" in pr:
                add("M6", pr["M6"], C=pr["C"])
    if c.get("mixed") and only is None:
        tra = train_rows(c, pos, all_objects=True)
        va, oka = gather(level, tra[f"id{level}"].to_numpy())
        add("M3_all", unit(va[oka]).mean(0))
        try:
            pra = probe(c, truth, pos, level, rng, all_objects=True)
            add("M5_all", pra["M5"], C=pra["C"], val_ap=pra["val_ap"])
        except ValueError as e:
            log("no probe (all objects)", id=c["id"], level=level, error=str(e))
    return meta, np.asarray(vecs, np.float32), truth


_G: dict = {}


def _build(ci: int) -> tuple[list[dict], np.ndarray, float]:
    """Worker: the query vectors of one concept (own seed per concept, so the result does not depend on the batch)."""
    c = _G["batch"][ci]
    t0 = time.time()
    rng = np.random.default_rng(int.from_bytes(c["id"].encode(), "little") % (1 << 32) + _G["level"])
    meta, Q, _ = queries(c, _G["level"], rng, _G.get("only"), _G.get("side"))
    return meta, Q, time.time() - t0


def _evaluate(ci: int) -> int:
    """Worker: the metrics of one concept's lists (search results shared from the parent by fork)."""
    from c10.st import layer

    c, level, tag = _G["batch"][ci], _G["level"], _G["tag"]
    meta, Q, q_s = _G["built"][ci]
    a = _G["offsets"][ci]
    lids, lsc = _G["ids"][a : a + len(Q)], _G["sc"][a : a + len(Q)]
    truth = Truth(c)
    lay = layer(level)
    groups: dict[str, list[int]] = {}
    for j, m in enumerate(meta):
        groups.setdefault(m["method"] if m["method"].startswith("M4") else f"{m['method']}#{j}", []).append(j)
    pos = positives(c) if c["type"] == "landcover" else None
    rows = []
    for gname, js in groups.items():
        if len(js) == 1:
            gi, gs = lids[js[0]], lsc[js[0]]
        else:  # multi-prototype: max over the prototypes' lists
            ci_ = np.concatenate([lids[j] for j in js])
            cs = np.concatenate([lsc[j] for j in js])
            keep = ci_ >= 0
            ci_, cs = ci_[keep], cs[keep]
            o = np.lexsort((ci_, -cs))
            ci_, cs = ci_[o], cs[o]
            _, first = np.unique(ci_, return_index=True)
            first.sort()
            gi, gs = ci_[first][: TOPK[level]], cs[first][: TOPK[level]]
        mt = evaluate(c, truth, level, gi, gs, lay)
        if c["type"] == "landcover" and len(js) == 1:
            mt["ap_sample"] = landcover_ap(c, truth, level, Q[js[0]].astype(np.float64), pos)
        rows.append({**meta[js[0]], "method": gname.split("#")[0], **mt})
    out = write_result(level, tag, c, rows)
    upload(out, f"results/{tag}/l{level}/{out.name}")
    np.save(out.with_suffix(".queries.npy"), Q)
    upload(out.with_suffix(".queries.npy"), f"results/{tag}/l{level}/{out.with_suffix('.queries.npy').name}")
    qm = out.with_suffix(".qmeta.json")  # the method (and seed / prototype) of every row of queries.npy
    qm.write_text(json.dumps(meta))
    upload(qm, f"results/{tag}/l{level}/{qm.name}")
    log("concept", id=c["id"], level=level, queries=len(Q), q_build_s=round(q_s, 1))
    return len(rows)


def run_batch(level: int, batch: list[dict], tag: str = "p2", tiles=None, k: int | None = None, only: tuple | None = None,
              side: str | None = None) -> None:
    """Query building and evaluation run in forked worker processes (one concept each); the search is one pass."""
    from multiprocessing import get_context

    from c10.fastexact import search_level

    _G.update(batch=batch, level=level, tag=tag, only=only, side=side)
    for split in ("train", "val", "test"):  # loaded once here, shared by the forked workers
        background(level, split)
    with get_context("fork").Pool(min(len(batch), 24)) as pool:
        built = pool.map(_build, range(len(batch)), chunksize=1)
    keep = [i for i, b in enumerate(built) if len(b[1])]
    _G["batch"] = batch = [batch[i] for i in keep]
    built = [built[i] for i in keep]
    if not built:
        return
    offsets = np.cumsum([0] + [len(b[1]) for b in built])[:-1]
    allQ = np.vstack([b[1] for b in built])
    test = tiles if tiles is not None else tiles_of("test")
    t0 = time.time()
    ids, sc, st = search_level(level, test, allQ, k or TOPK[level])
    search_s = time.time() - t0
    _G.update(built=built, offsets=offsets, ids=ids, sc=sc)
    t1 = time.time()
    with get_context("fork").Pool(min(len(batch), 32)) as pool:
        pool.map(_evaluate, range(len(batch)), chunksize=1)
    log("batch done", level=level, concepts=len(batch), queries=len(allQ), search_s=round(search_s, 1),
        eval_s=round(time.time() - t1, 1), gmac=st["gmac_per_s_wall"])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--level", type=int, required=True)
    p.add_argument("--batch", type=int, required=True)
    p.add_argument("--size", type=int, required=True)
    args = p.parse_args()
    cs = concepts()
    mixed = [c["id"] for c in cs if c["source"] == "osm" and 0.2 <= c.get("point_share", 0) <= 0.8
             and not c.get("point_dominated")][:POLY_VS_ALL]
    batch = cs[args.batch * args.size : (args.batch + 1) * args.size]
    for c in batch:
        c["mixed"] = c["id"] in mixed
    run_batch(args.level, batch)


if __name__ == "__main__":
    main()
