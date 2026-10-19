"""Atlas P3: M8 cluster-label bridge (10 m) and M10 simulated relevance feedback (40 m and 10 m).

    python -m c10.atlasp3 m8 --batch 0 --size 90
    python -m c10.atlasp3 m10 --level 40 --batch 0 --size 40

M8: the converged v2 k = 65,536 index (cluster10m v2: centroids + per-tile cluster grids). Share of a cluster =
the concept's TRAIN positive samples in it / the cluster's cells in the TRAIN tiles (clusters with >= MIN_POS
samples); query = size-weighted mean of the centroids of the N clusters with the highest share (N = 1, 5, 20),
searched exactly on the TEST tiles at 10 m.
M10: start from M3 (the P2 query of the same level). Each round: exact search on TEST; the oracle labels the top
FEEDBACK unlabelled sites (OBJECT concepts) or cells (LANDCOVER) with the ground truth (clean) or with 10 % of the
labels flipped (noisy); the cells of labelled sites (at most CELLS_PER_SITE each) become positives / negatives; an
M5-style probe is refitted on them plus N_BG TRAIN background negatives (Rocchio update q + mean(pos) - 0.5 mean(neg)
while there are < 3 positives). Precision is measured on the sites (cells) not labelled so far (residual: labelled
ones would inflate it). ROUNDS rounds after the start.
Outputs DATA/results/m8/l10/<concept>.json and results/m10/l{L}/<concept>.json.
"""

import argparse
import json
import os
import subprocess

import numpy as np

from c10.atlascore import (TOPK, Truth, background, concepts, evaluate, fit_probe, gather, positives, safe, site_hits,
                           tiles_of, train_rows, unit, write_result)
from c10.common import DATA, log, upload

MIN_POS = 3
NS = (1, 5, 20)
ROUNDS = 5
FEEDBACK = 20
CELLS_PER_SITE = 50
N_BG = 20_000
FLIP = 0.10
V2 = os.environ.get("C10_V1_BUCKET", "") + "/v2"


def index65() -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    from c10.st import layer

    d = DATA / "index" / "k65536"
    if not (d / "grids" / "done").exists():
        (d / "grids").mkdir(parents=True, exist_ok=True)
        subprocess.run(["gcloud", "storage", "cp", f"{V2}/train-k65536/centroids-k65536.npy", str(d / "centroids.npy")], check=True)
        subprocess.run(["gcloud", "storage", "rsync", "--recursive", f"{V2}/assign-k65536/grids", str(d / "grids")], check=True)
        (d / "grids" / "done").write_text("ok")
    lay = layer(10)
    grids = [np.load(d / "grids" / f"{m.tile_id}.npz")["assignment"] for m in lay.tiles]
    cents = np.load(d / "centroids.npy").astype(np.float64)
    sz = d / "train_sizes.npy"
    if not sz.exists():
        size = np.zeros(len(cents), np.int64)
        for t in tiles_of("train"):
            g = grids[t]
            size += np.bincount(g[g != 0xFFFFFFFF], minlength=len(cents))
        np.save(sz, size)
    return grids, cents, np.load(sz)


def m8(batch: list[dict]) -> None:
    from c10.fastexact import search_level
    from c10.st import layer

    grids, cents, size = index65()
    meta, Q = [], []
    for c in batch:
        tr = train_rows(c, positives(c))
        ids = tr["id10"].to_numpy()
        ids = ids[ids >= 0]
        t, o = ids >> 32, ids & 0xFFFFFFFF
        cl = np.array([grids[int(a)][int(b)] for a, b in zip(t, o, strict=True)], np.int64)
        cl = cl[cl != 0xFFFFFFFF]
        if not len(cl):
            continue
        cnt = np.bincount(cl, minlength=len(cents))
        share = np.where((cnt >= MIN_POS) & (size > 0), cnt / np.maximum(size, 1), 0)
        order = np.argsort(-share)
        for n in NS:
            top = order[:n][share[order[:n]] > 0]
            if not len(top):
                continue
            q = (size[top, None] * cents[top]).sum(0)
            meta.append({"concept": c["id"], "method": f"M8_n{n}", "clusters": top.tolist(), "share": share[top].round(5).tolist()})
            Q.append(q / np.linalg.norm(q))
    if not Q:
        return
    ids, sc, st = search_level(10, tiles_of("test"), np.asarray(Q, np.float32), TOPK[10])
    lay = layer(10)
    rows: dict[str, list] = {}
    for j, m in enumerate(meta):
        c = next(x for x in batch if x["id"] == m["concept"])
        rows.setdefault(c["id"], []).append(m | evaluate(c, Truth(c), 10, ids[j], sc[j], lay))
    for c in batch:
        if c["id"] in rows:
            out = write_result(10, "m8", c, rows[c["id"]])
            upload(out, f"results/m8/l10/{out.name}")
    log("m8 done", concepts=len(rows), queries=len(Q), gmac=st["gmac_per_s_wall"])


def m3_query(c: dict, level: int, start: str = "m3") -> np.ndarray | None:
    """The starting query of relevance feedback: P2's M3 centroid, or (start = "m9") P4's zero-shot M9_lin_bge."""
    if start == "m9":
        r = DATA / "results" / "m9" / f"l{level}" / f"{safe(c['id'])}.json"
        if not r.with_suffix(".qmeta.json").exists():
            return None
        meta = json.loads(r.with_suffix(".qmeta.json").read_text())
        i = next((i for i, m in enumerate(meta) if m["method"] == "M9_lin_bge"), None)
        return None if i is None else np.load(r.with_suffix(".queries.npy"))[i].astype(np.float64)
    r = DATA / "results" / "p2" / f"l{level}" / f"{safe(c['id'])}.json"
    if not r.exists():
        return None
    Q = np.load(r.with_suffix(".queries.npy"))
    meta = json.loads(r.with_suffix(".qmeta.json").read_text())
    i = next((i for i, m in enumerate(meta) if m["method"] == "M3"), None)
    return None if i is None else Q[i].astype(np.float64)


def m10(level: int, batch: list[dict], start: str = "m3") -> None:
    from c10.fastexact import search_level
    from c10.st import cell_xy, layer

    lay = layer(level)
    test = tiles_of("test")
    rng = np.random.default_rng(31 + level)
    state = {}
    for c in batch:
        q0 = m3_query(c, level, start)
        if q0 is None:
            continue
        truth = Truth(c)
        bg = background(level, "train")
        keep = np.flatnonzero(~truth.point_positive(bg["ax"].astype(np.float64), bg["ay"].astype(np.float64)))
        neg_bg = unit(bg["vec"][np.sort(rng.choice(keep, size=min(N_BG, len(keep)), replace=False))])
        for oracle in ("clean", "noisy"):
            state[(c["id"], oracle)] = {"c": c, "truth": truth, "q": q0.copy(), "q0": q0, "pos": [], "neg": [], "labelled": set(),
                                        "rounds": [], "neg_bg": neg_bg}
    for rnd in range(ROUNDS + 1):
        keys = list(state)
        if not keys:
            break
        Q = np.asarray([state[k]["q"] for k in keys], np.float32)
        ids, sc, _ = search_level(level, test, Q, TOPK[level])
        for j, k in enumerate(keys):
            s = state[k]
            c, truth = s["c"], s["truth"]
            li, ls = ids[j], sc[j]
            ok = li >= 0
            li, ls = li[ok], ls[ok]
            un = np.array([int(x) not in s["labelled"] for x in li], bool)
            zone, x, y, ax, ay = cell_xy(lay, li)
            if c["type"] == "landcover":
                lab = truth.point_positive(ax, ay)
                res_prec = float(lab[un][:1000].mean()) if un.any() else None
                cand = [(np.array([i]), bool(lab[i])) for i in np.flatnonzero(un)[:FEEDBACK]]
            else:
                sh = site_hits(c, truth, level, zone, x, y, ax, ay, ls)
                sh_un = [(cells, bool(h)) for cells, h in sh if not any(int(li[i]) in s["labelled"] for i in cells[:5])]
                res_prec = float(np.mean([h for _, h in sh_un[:50]])) if sh_un else None
                cand = sh_un[:FEEDBACK]
            s["rounds"].append({"round": rnd, "residual_precision": None if res_prec is None else round(res_prec, 4),
                                "positives": len(s["pos"]), "negatives": len(s["neg"])})
            if rnd == ROUNDS:
                continue
            for cells, hit in cand:
                label = hit if k[1] == "clean" or rng.random() >= FLIP else not hit
                cells = cells[np.argsort(-ls[cells])][:CELLS_PER_SITE]
                v, okv = gather(level, li[cells])
                (s["pos"] if label else s["neg"]).append(unit(v[okv]))
                s["labelled"].update(int(li[i]) for i in cells)
            pos = np.vstack(s["pos"]) if s["pos"] else np.empty((0, 64))
            neg = np.vstack(s["neg"]) if s["neg"] else np.empty((0, 64))
            if len(pos) >= 3 * CELLS_PER_SITE // 10 and len(s["pos"]) >= 3:
                s["q"] = fit_probe(pos, np.vstack([neg, s["neg_bg"]]), 1.0)
            else:  # Rocchio while there are too few positives
                q = s["q0"] + (pos.mean(0) if len(pos) else 0) - 0.5 * (neg.mean(0) if len(neg) else 0)
                s["q"] = q / np.linalg.norm(q)
        log("m10 round", level=level, round=rnd, queries=len(keys))
    for c in batch:
        rows = [{"oracle": o, "rounds": state[(c["id"], o)]["rounds"]} for o in ("clean", "noisy") if (c["id"], o) in state]
        if rows:
            tag = "m10" if start == "m3" else "m10_from_m9"
            out = write_result(level, tag, c, rows)
            upload(out, f"results/{tag}/l{level}/{out.name}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["m8", "m10"])
    p.add_argument("--level", type=int, default=10)
    p.add_argument("--batch", type=int, required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--start", default="m3", choices=["m3", "m9"])
    args = p.parse_args()
    cs = concepts()
    batch = cs[args.batch * args.size : (args.batch + 1) * args.size]
    if args.what == "m8":
        m8(batch)
    else:
        m10(args.level, batch, args.start)


if __name__ == "__main__":
    main()
