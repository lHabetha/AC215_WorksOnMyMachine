"""Atlas P5: more resolutions, East/West transfer, M7 MLP re-rank, index check, composition.

    python -m c10.atlasp5 levels --level 20 --batch 0 --size 24     # M3 / M5 / M6 at 20, 80, 160 m
    python -m c10.atlasp5 transfer --level 40 --batch 0 --size 24   # M3 / M5: east -> west, west -> east (+ baselines)
    python -m c10.atlasp5 m7 --level 40 --batch 0 --size 40         # MLP re-rank of the top RERANK_K of M6
    python -m c10.atlasp5 index --level 10 --batch 0 --size 120     # best single vector through the cluster indexes
    python -m c10.atlasp5 compose                                   # ~10 object x landcover pairs (40 m)

- transfer: probes and centroids trained on the TRAIN tiles of one side (east / west of -100 deg, c10.atlassplits),
  searched on the TEST tiles of the other side; baseline = trained on the same side as the TEST tiles. drop =
  baseline - transfer (precision@50 / cell precision@1,000).
- m7: candidates = the top RERANK_K cells of the concept's M6 probe (exact, TEST tiles); an MLP 64 -> 256 -> 1 (torch,
  BCE, class-balanced) trained on the TRAIN positives vs TRAIN background (incl. the 2,000 cells M6 scores highest)
  re-scores them; both lists (M6 order and MLP order of the same candidates) are evaluated. Not index-compatible:
  a second stage only.
- index: the concept's best single-vector method (M2, M2b_*, M3, M5, M6 by the headline metric at that level) is
  searched exactly on TEST and its list is restricted to the cells of the clusters closest to the query until
  SHARES of the TEST cells are scanned (exact int8 scores within: equal to the scan's ranking down to the list depth);
  10 m: the v2 k = 65,536 and k = 131,072 indexes; 40 m: the whole-US k = 16,384 centroids (TEST cells assigned with
  HNSW ef 32). Loss = exact minus index.
- compose: pairs (object concept A, landcover concept B) with >= 30 TEST objects of A whose representative point has
  B; ground truth = those objects. (i) vector sum normalise(w_A + w_B) of the 40 m M5 probes; (ii) "search A, filter
  by B": A's M5 list, keeping cells whose B-probe score is in the top 20 % of the TEST background sample.
"""

import argparse
import json
import os
import subprocess

import numpy as np

from c10.atlascore import (TOPK, Truth, background, concepts, evaluate, gather, positives, safe, tiles_of, train_rows,
                           unit, write_result)
from c10.common import DATA, log, upload

RERANK_K = 5000
SHARES = (0.001, 0.004)
V2 = os.environ.get("C10_V1_BUCKET", "") + "/v2"
L40_CENTROIDS = "gs://earthgrep-dev-layers/runs/20261015T012348Z-1c12cb23/centroids-k16384.npy"


def p2_vector(c: dict, level: int, method: str) -> np.ndarray | None:
    r = DATA / "results" / "p2" / f"l{level}" / f"{safe(c['id'])}.json"
    qm = r.with_suffix(".qmeta.json")
    if not qm.exists():
        return None
    meta = json.loads(qm.read_text())
    i = next((i for i, m in enumerate(meta) if m["method"] == method), None)
    return None if i is None else np.load(r.with_suffix(".queries.npy"))[i].astype(np.float64)


def best_single(c: dict, level: int) -> str | None:
    r = DATA / "results" / "p2" / f"l{level}" / f"{safe(c['id'])}.json"
    if not r.exists():
        return None
    key = "precision@50" if c["type"] == "object" else "cell_precision@1000"
    rows = [x for x in json.loads(r.read_text())["rows"] if x["method"] in ("M2", "M2b_20", "M2b_50", "M3", "M5", "M6")
            and x.get(key) is not None]
    return max(rows, key=lambda x: x[key])["method"] if rows else None


def search_test(level: int, Q: np.ndarray, k: int, tiles=None):
    from c10.fastexact import search_level

    return search_level(level, tiles if tiles is not None else tiles_of("test"), np.asarray(Q, np.float32), k)


def transfer(level: int, batch: list[dict]) -> None:
    from c10.atlasp2 import run_batch

    for train_side, test_side in (("east", "west"), ("west", "east"), ("west", "west"), ("east", "east")):
        tiles = tiles_of("test", test_side)
        run_batch(level, [dict(c) for c in batch], tag=f"transfer/{train_side}-to-{test_side}", tiles=tiles,
                  only=("M3", "M5"), side=train_side)


def m7(level: int, batch: list[dict]) -> None:
    import torch

    from c10.atlasp2 import negatives

    meta, Q = [], []
    for c in batch:
        w = p2_vector(c, level, "M6")
        if w is not None:
            meta.append(c)
            Q.append(w)
    if not Q:
        return
    ids, sc, _ = search_test(level, np.asarray(Q), RERANK_K)
    from c10.st import layer

    lay = layer(level)
    rng = np.random.default_rng(7)
    for j, c in enumerate(meta):
        truth = Truth(c)
        tr = train_rows(c, positives(c))
        v, ok = gather(level, tr[f"id{level}"].to_numpy())
        xp = unit(v[ok])
        if len(xp) < 20:
            continue
        xn, _ = negatives(c, truth, level, "train", 100_000, rng)
        pool, _ = negatives(c, truth, level, "train", 0, rng)
        hard = pool[np.argsort(-(pool @ Q[j]))[:2000]]
        X = torch.tensor(np.vstack([xp, xn, hard]), dtype=torch.float32)
        y = torch.tensor(np.r_[np.ones(len(xp)), np.zeros(len(xn) + len(hard))], dtype=torch.float32)
        wts = torch.tensor(np.r_[np.full(len(xp), 0.5 / len(xp)), np.full(len(xn) + len(hard), 0.5 / (len(xn) + len(hard)))],
                           dtype=torch.float32) * len(y)
        torch.manual_seed(0)
        net = torch.nn.Sequential(torch.nn.Linear(64, 256), torch.nn.ReLU(), torch.nn.Linear(256, 1))
        opt = torch.optim.Adam(net.parameters(), lr=1e-3, weight_decay=1e-5)
        for _ in range(30):
            perm = torch.randperm(len(y))
            for s in range(0, len(y), 4096):
                b = perm[s : s + 4096]
                opt.zero_grad()
                loss = torch.nn.functional.binary_cross_entropy_with_logits(net(X[b])[:, 0], y[b], weight=wts[b])
                loss.backward()
                opt.step()
        li, ls = ids[j], sc[j]
        keep = li >= 0
        li, ls = li[keep], ls[keep]
        cv, cok = gather(level, li)
        with torch.no_grad():
            ms = net(torch.tensor(unit(cv), dtype=torch.float32))[:, 0].numpy()
        ms[~cok] = -np.inf
        o = np.argsort(-ms, kind="stable")
        rows = [{"method": "M6_top5000"} | evaluate(c, truth, level, li, ls, lay),
                {"method": "M7_mlp_rerank"} | evaluate(c, truth, level, li[o], ms[o].astype(np.float32), lay)]
        out = write_result(level, "m7", c, rows)
        upload(out, f"results/m7/l{level}/{out.name}")
    log("m7 done", level=level, concepts=len(meta))


def cluster_lookup(level: int, index: str):
    """Per-tile cluster grid (uint32, 0xFFFFFFFF masked) for every subset tile, centroids, TEST cluster sizes."""
    from c10.st import layer

    lay = layer(level)
    d = DATA / "index" / index
    d.mkdir(parents=True, exist_ok=True)
    test = tiles_of("test")
    if index == "l40k16384":
        import faiss

        from c10.train import hnsw

        if not (d / "centroids.npy").exists():
            subprocess.run(["gcloud", "storage", "cp", L40_CENTROIDS, str(d / "centroids.npy")], check=True)
        cents = np.load(d / "centroids.npy").astype(np.float32)
        faiss.omp_set_num_threads(os.cpu_count())
        ix = hnsw(cents, 32)
        grids = {}
        for t in test:
            v = np.asarray(lay.vectors(t))
            ok = np.flatnonzero(v[:, 0] != -128)
            g = np.full(len(v), 0xFFFFFFFF, np.uint32)
            if len(ok):
                _, lab = ix.search(unit(v[ok]).astype(np.float32), 1)
                g[ok] = lab[:, 0]
            grids[t] = g
    else:
        k = index[1:]
        if not (d / "grids" / "done").exists():
            (d / "grids").mkdir(parents=True, exist_ok=True)
            subprocess.run(["gcloud", "storage", "cp", f"{V2}/train-{index}/centroids-k{k}.npy", str(d / "centroids.npy")], check=True)
            subprocess.run(["gcloud", "storage", "rsync", "--recursive", f"{V2}/assign-{index}/grids", str(d / "grids")], check=True)
            (d / "grids" / "done").write_text("ok")
        cents = np.load(d / "centroids.npy").astype(np.float32)
        grids = {t: np.load(d / "grids" / f"{lay.tiles[t].tile_id}.npz")["assignment"] for t in test}
    sizes = np.zeros(len(cents), np.int64)
    for g in grids.values():
        sizes += np.bincount(g[g != 0xFFFFFFFF], minlength=len(cents))
    return grids, cents.astype(np.float64), sizes


def index_check(level: int, batch: list[dict]) -> None:
    from c10.st import layer

    meta, Q = [], []
    for c in batch:
        m = best_single(c, level)
        v = p2_vector(c, level, m) if m else None
        if v is not None:
            meta.append((c, m))
            Q.append(v)
    if not Q:
        return
    ids, sc, _ = search_test(level, np.asarray(Q), TOPK[level])
    lay = layer(level)
    indexes = ("k65536", "k131072") if level == 10 else ("l40k16384",)
    looked = {ix: cluster_lookup(level, ix) for ix in indexes}
    for j, (c, m) in enumerate(meta):
        truth = Truth(c)
        li, ls = ids[j], sc[j]
        keep = li >= 0
        li, ls = li[keep], ls[keep]
        rows = [{"method": m, "index": "exact", "share": 1.0} | evaluate(c, truth, level, li, ls, lay)]
        for ix, (grids, cents, sizes) in looked.items():
            t, o = li >> 32, li & 0xFFFFFFFF
            cl = np.array([grids[int(a)][int(b)] for a, b in zip(t, o, strict=True)], np.int64)
            order = np.argsort(-(cents @ Q[j]), kind="stable")
            cum = np.cumsum(sizes[order])
            for share in SHARES:
                n = int(np.searchsorted(cum, share * cum[-1])) + 1
                sel = np.isin(cl, order[:n])
                rows.append({"method": m, "index": ix, "share": share, "clusters": n} | evaluate(c, truth, level, li[sel], ls[sel], lay))
        out = write_result(level, "index", c, rows)
        upload(out, f"results/index/l{level}/{out.name}")
    log("index check done", level=level, concepts=len(meta))


def compose() -> None:
    from c10.st import layer

    level = 40
    cs = concepts()
    objs = [c for c in cs if c["type"] == "object" and c["n"]["test"] >= 100 and not c.get("point_dominated")]
    lands = [c for c in cs if c["source"] in ("nlcd", "cdl")]
    import geopandas as gpd

    allobj = gpd.read_parquet(DATA / "labels" / "objects.parquet")
    pairs = []
    for b in lands:
        tb = Truth(b)
        for a in objs:
            o = allobj[(allobj["concept"] == a["id"]) & (allobj["split"] == "test")]
            if len(o) < 30:
                continue
            ax, ay = o.to_crs("EPSG:5070").geometry.representative_point().x.to_numpy(), o.to_crs("EPSG:5070").geometry.representative_point().y.to_numpy()
            inb = tb.raster_class(ax, ay) == b["code"]
            if inb.sum() >= 30 and inb.mean() <= 0.8:
                pairs.append((inb.sum(), a, b, o.index[inb].to_numpy()))
    pairs.sort(key=lambda p: -p[0])
    chosen, used = [], set()
    for _n, a, b, rows in pairs:
        if a["id"] in used or len(chosen) >= 10:
            continue
        chosen.append((a, b, rows))
        used.add(a["id"])
    lay = layer(level)
    Q, meta = [], []
    for a, b, _ in chosen:
        wa, wb = p2_vector(a, level, "M5"), p2_vector(b, level, "M5")
        if wa is None or wb is None:
            continue
        s = wa + wb
        Q += [s / np.linalg.norm(s), wa]
        meta.append((a, b, wb))
    ids, sc, _ = search_test(level, np.asarray(Q), TOPK[level])
    bg = background(level, "test")
    results = []
    for j, (a, b, wb) in enumerate(meta):
        sub = allobj.loc[next(r for x, y, r in chosen if x["id"] == a["id"])]
        truth = Truth(a, allobj)
        truth.split = np.where(np.isin(truth.objs.index.to_numpy(), sub.index.to_numpy()), "test", "other")
        thr = np.quantile(unit(bg["vec"]) @ wb, 0.8)
        li, ls = ids[2 * j + 1], sc[2 * j + 1]
        keep = li >= 0
        li, ls = li[keep], ls[keep]
        v, ok = gather(level, li)
        fsel = ok & (unit(v) @ wb >= thr)
        ri, rs = ids[2 * j], sc[2 * j]
        rows = [{"pair": f"{a['name']} x {b['name']}", "method": "vector_sum"} | evaluate(a, truth, level, ri[ri >= 0], rs[ri >= 0], lay),
                {"pair": f"{a['name']} x {b['name']}", "method": "search_A_filter_B"} | evaluate(a, truth, level, li[fsel], ls[fsel], lay),
                {"pair": f"{a['name']} x {b['name']}", "method": "A_only"} | evaluate(a, truth, level, li, ls, lay)]
        results += rows
    out = DATA / "results" / "compose" / "compose.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"level": level, "rows": results}))
    upload(out, "results/compose/compose.json")
    log("compose done", pairs=len(meta))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["levels", "transfer", "m7", "index", "compose"])
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--batch", type=int, default=0)
    p.add_argument("--size", type=int, default=24)
    args = p.parse_args()
    cs = concepts()
    batch = cs[args.batch * args.size : (args.batch + 1) * args.size]
    if args.what == "levels":
        from c10.atlasp2 import run_batch

        run_batch(args.level, batch, tag="p5lev", only=("M3", "M5", "M6"))
    elif args.what == "transfer":
        transfer(args.level, batch)
    elif args.what == "m7":
        m7(args.level, batch)
    elif args.what == "index":
        index_check(args.level, batch)
    else:
        compose()


if __name__ == "__main__":
    main()
