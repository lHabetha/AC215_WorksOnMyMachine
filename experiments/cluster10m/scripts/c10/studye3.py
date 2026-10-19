"""Study E3: fast cluster search (scan the closest clusters exactly, int8 re-rank) vs exact search.

    python -m c10.studye3 --index k65536            # 10 m, converged v2 index (grids from the v2 assignment)
    python -m c10.studye3 --index k131072           # 10 m, k = 131,072
    python -m c10.studye3 --index l40k16384         # 40 m, the whole-US k = 16,384 centroids, subset re-assigned

For a query and a share s, clusters are taken in order of centroid . query until they hold >= s of the subset's
valid cells; every cell in them is scored exactly, so the method's ranked list is the exact list restricted to the
scanned clusters (from the exact lists of DATA/exact, which hold the top st.TOP_N cells: a scan's ranking is exact
down to that depth). Sites and metrics as in E1/E2: single seeds over the whole subset (full lists), mean5 and concept
on the TEST tiles (the test-only lists). Output DATA/results/e3-{index}.csv.
"""

import argparse
import csv
import json
import os
import subprocess
import time
from multiprocessing import get_context

import numpy as np

from c10.common import DATA, log, upload
from c10.st import Truth, evaluate, layer

SHARES = (0.0005, 0.001, 0.004)
V2 = os.environ.get("C10_V1_BUCKET", "") + "/v2"
L40_CENTROIDS = "gs://earthgrep-dev-layers/runs/20261015T012348Z-1c12cb23/centroids-k16384.npy"
G: dict = {}


def fetch(src: str, dst) -> None:
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["gcloud", "storage", "cp", src, str(dst)], check=True)


def grids_10m(label: str, lay) -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    """Per-tile cluster grids (uint32), centroids and cluster sizes of a v2 (or study E4) assignment."""
    d = DATA / "index" / label
    info = DATA / "results" / f"index-{label}.json"  # written by c10.studyidx (E4); k65536 is always the v2 index
    src = json.loads(info.read_text())["prefix"] if info.exists() else V2
    k = label[1:]
    fetch(f"{src}/train-{label}/centroids-k{k}.npy", d / "centroids.npy")
    fetch(f"{src}/assign-{label}/sizes.npy", d / "sizes.npy")
    if not (d / "grids" / "done").exists():
        (d / "grids").mkdir(parents=True, exist_ok=True)
        subprocess.run(["gcloud", "storage", "rsync", "--recursive", f"{src}/assign-{label}/grids", str(d / "grids")],
                       check=True)
        (d / "grids" / "done").write_text("ok")
    grids = [np.load(d / "grids" / f"{m.tile_id}.npz")["assignment"] for m in lay.tiles]
    return grids, np.load(d / "centroids.npy").astype(np.float32), np.load(d / "sizes.npy")


def grids_40m(lay) -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    """Assign every valid 40 m cell of the subset to the whole-US k = 16,384 centroids (HNSW ef 32)."""
    import faiss

    from c10.train import hnsw

    d = DATA / "index" / "l40k16384"
    fetch(L40_CENTROIDS, d / "centroids.npy")
    cents = np.load(d / "centroids.npy").astype(np.float32)
    faiss.omp_set_num_threads(os.cpu_count())
    index = hnsw(cents, 32)
    grids, sizes = [], np.zeros(len(cents), np.int64)
    t0 = time.time()
    for t in range(len(lay.tiles)):
        v = np.asarray(lay.vectors(t))
        ok = np.flatnonzero(v[:, 0] != -128)
        f = v[ok].astype(np.float32)
        f = (f / 127.5) ** 2 * np.sign(f)
        f /= np.linalg.norm(f, axis=1, keepdims=True)
        grid = np.full(len(v), 0xFFFFFFFF, np.uint32)
        if len(ok):
            _, lab = index.search(f, 1)
            grid[ok] = lab[:, 0]
            sizes += np.bincount(lab[:, 0], minlength=len(cents))
        grids.append(grid)
    log("assigned l40", s=round(time.time() - t0), cells=int(sizes.sum()))
    return grids, cents, sizes


def task(args: tuple) -> dict:
    qi, share = args
    q = G["queries"][qi]
    cls, lv = q["cls"], G["level"]
    ids, sc, cl = G["lists"][qi]
    order = np.argsort(-(G["cents"] @ G["q"][qi]), kind="stable")
    cum = np.cumsum(G["sizes"][order])
    m = int(np.searchsorted(cum, share * cum[-1])) + 1
    keep = np.isin(cl, order[:m])
    rows = G["cls_rows"][cls]
    radius = G["groups"][cls]["radius_m"]
    if q["kind"] == "single":
        res = evaluate(G["truth"], cls, G["lay"], ids[keep], sc[keep], lv, radius, set(q["exclude"]), rows)
    else:
        rows_t = rows[G["test_obj"][rows]]
        res = evaluate(G["truth"], cls, G["lay"], ids[keep], sc[keep], lv, radius, set(q["exclude"]), rows_t,
                       tiles_ok=G["test_tiles"])
    res.update({"qid": q["qid"], "cls": cls, "kind": q["kind"], "share": share, "clusters": m,
                "scanned_share": round(float(cum[m - 1] / cum[-1]), 6), "list_cells": int(keep.sum())})
    return res


def main() -> None:
    from earthgrep_index.layerview import split_ids

    p = argparse.ArgumentParser()
    p.add_argument("--index", required=True, choices=["k65536", "k131072", "l40k16384"])
    args = p.parse_args()
    lv = 40 if args.index == "l40k16384" else 10
    lay = layer(lv)
    grids, cents, sizes = grids_40m(lay) if lv == 40 else grids_10m(args.index, lay)
    qs = json.loads((DATA / "seeds" / "queries.json").read_text())
    z, zt = np.load(DATA / "exact" / f"l{lv}.npz"), np.load(DATA / "exact" / f"l{lv}-test.npz")
    all_ids, all_sc = z["ids"], z["scores"]
    test_ids, test_sc = zt["ids"], zt["scores"]  # E2 queries (mean5, concept): the TEST-tile lists
    lists = []
    for qi, q in enumerate(qs["queries"]):
        ids, sc = (all_ids[qi], all_sc[qi]) if q["kind"] == "single" else (test_ids[qi], test_sc[qi])
        keep = ids >= 0
        ids, sc = ids[keep], sc[keep]
        t, o = split_ids(ids)
        cl = np.empty(len(ids), np.int64)
        for tt in np.unique(t):
            sel = t == tt
            cl[sel] = grids[int(tt)][o[sel]]
        lists.append((ids, sc, cl))
    del grids
    truth = Truth()
    test = np.ones(len(lay.tiles), bool)
    test[qs["train_tiles"]] = False
    G.update({"level": lv, "lay": lay, "cents": cents, "sizes": sizes, "lists": lists, "truth": truth,
              "queries": qs["queries"], "q": np.load(DATA / "seeds" / f"q-l{lv}.npy"),
              "groups": json.loads((DATA / "seeds" / "groups.json").read_text())["groups"],
              "cls_rows": {c: np.flatnonzero(truth.objs["cls"].to_numpy() == c) for c in set(truth.objs["cls"])},
              "test_obj": truth.objs["test"].to_numpy(), "test_tiles": test})
    tasks = [(qi, s) for qi in range(len(qs["queries"])) for s in SHARES]
    with get_context("fork").Pool(32) as pool:
        res = pool.map(task, tasks, chunksize=1)
    out = DATA / "results"
    out.mkdir(parents=True, exist_ok=True)
    cols = ["index", "cls", "qid", "kind", "share", "scanned_share", "clusters", "precision@50", "precision@200",
            "recall@200", "cell_precision@1000", "sites", "list_cells"]
    path = out / f"e3-{args.index}.csv"
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in res:
            w.writerow(r | {"index": args.index})
    upload(path, f"results/{path.name}")
    log("done", index=args.index, rows=len(res))


if __name__ == "__main__":
    main()
