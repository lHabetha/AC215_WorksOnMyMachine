"""Study E1 (resolution vs object size) and E2 (query construction) from the exact lists.

    python -m c10.studyeval

E1, per class and single-seed query, over the whole subset: A = 40 m exact, A2 = 20 m exact, B = 10 m exact,
C = hybrid 40 m -> 10 m (the 40 m exact list's top HYBRID_SITES sites; all 10 m cells inside their 40 m cells are
re-scored with the 10 m query and ranked), C2 = the same from 20 m. Latency: an exact method costs one full scan of
the subset at its level (DATA/exact/l*.json, all queries batched in that pass); a hybrid adds its measured 10 m re-rank.
E2, per class, on the TEST tiles only (results and objects): single seeds, mean of the 5 seeds, concept vector
(TRAIN tiles), at 10, 20 and 40 m, from exact passes over the TEST tiles only (c10.studyexact --test-only).
Excluded objects: the seed(s); none for the concept vector.
Outputs DATA/results/e1.csv, e2.csv, e1-found.json (objects found per query and method, for the examples).
"""

import csv
import json
import time
from multiprocessing import get_context

import numpy as np

from c10.common import DATA, log, upload, write_json
from c10.st import LEVELS, Truth, cell_xy, evaluate, layer, sites

HYBRID_SITES = 1000
SCALE = np.float32(1 / 127.5**2)
G: dict = {}


def _init() -> None:
    G["lays"] = {lv: layer(lv) for lv in LEVELS}
    G["truth"] = Truth()
    G["groups"] = json.loads((DATA / "seeds" / "groups.json").read_text())["groups"]
    qs = json.loads((DATA / "seeds" / "queries.json").read_text())
    G["queries"] = qs["queries"]
    test = np.ones(len(G["lays"][40].tiles), bool)
    test[qs["train_tiles"]] = False
    G["test_tiles"] = test
    G["ex"], G["ex_test"] = {}, {}
    for lv in LEVELS:
        for key, name in (("ex", f"l{lv}"), ("ex_test", f"l{lv}-test")):
            z = np.load(DATA / "exact" / f"{name}.npz")  # materialise: an NpzFile re-reads an array on every access
            G[key][lv] = {"ids": z["ids"], "scores": z["scores"]}
    G["q"] = {lv: np.load(DATA / "seeds" / f"q-l{lv}.npy") for lv in LEVELS}
    objs = G["truth"].objs
    G["cls_rows"] = {c: np.flatnonzero(objs["cls"].to_numpy() == c) for c in G["groups"]}
    G["test_obj"] = objs["test"].to_numpy()


def ranked(level: int, qi: int, test: bool = False) -> tuple[np.ndarray, np.ndarray]:
    ex = G["ex_test" if test else "ex"][level]
    ids, sc = ex["ids"][qi], ex["scores"][qi]
    keep = ids >= 0
    return ids[keep], sc[keep]


def hybrid(src: int, qi: int, radius: float) -> tuple[np.ndarray, np.ndarray, float]:
    """10 m cells inside the top HYBRID_SITES sites of the src-level list, re-scored with the 10 m query."""
    from earthgrep_index.layerview import split_ids

    lays = G["lays"]
    ids, sc = ranked(src, qi)
    zone, x, y, _, _ = cell_xy(lays[src], ids)
    top = sites(zone, x, y, sc, radius, src)[:HYBRID_SITES]
    t0 = time.time()
    cells = ids[np.concatenate(top)] if top else np.empty(0, np.int64)
    tiles, offs = split_ids(cells)
    f = src // 10
    wsrc = np.array([m.width for m in lays[src].tiles])[tiles]
    w10 = np.array([m.width for m in lays[10].tiles])[tiles]
    r, c = offs // wsrc, offs % wsrc
    kids = [(tiles.astype(np.int64) << 32) | ((r * f + i) * w10 + (c * f + j)) for i in range(f) for j in range(f)]
    ids10 = np.unique(np.concatenate(kids)) if kids else np.empty(0, np.int64)
    raw = lays[10].gather(ids10)
    ok = raw[:, 0] != -128
    v = raw[ok].astype(np.float32)
    v *= np.abs(v)
    s = v @ (G["q"][10][qi] * SCALE)
    order = np.argsort(-s, kind="stable")
    return ids10[ok][order], s[order], time.time() - t0


def task(args: tuple) -> dict:
    exp, qi, method = args
    q = G["queries"][qi]
    cls = q["cls"]
    radius = G["groups"][cls]["radius_m"]
    rows = G["cls_rows"][cls]
    exclude = set(q["exclude"])
    t0 = time.time()
    if exp == "e1":
        if method in ("A", "A2", "B"):
            lv = {"A": 40, "A2": 20, "B": 10}[method]
            ids, sc = ranked(lv, qi)
            m = evaluate(G["truth"], cls, G["lays"][lv], ids, sc, lv, radius, exclude, rows)
            m["rerank_s"] = 0.0
        else:
            src = 40 if method == "C" else 20
            ids, sc, rr = hybrid(src, qi, radius)
            m = evaluate(G["truth"], cls, G["lays"][10], ids, sc, 10, radius, exclude, rows)
            m["rerank_s"] = round(rr, 3)
    else:
        lv = method
        ids, sc = ranked(lv, qi, test=True)
        rows_t = rows[G["test_obj"][rows]]
        m = evaluate(G["truth"], cls, G["lays"][lv], ids, sc, lv, radius, exclude, rows_t, tiles_ok=G["test_tiles"])
    m.update({"exp": exp, "qid": q["qid"], "cls": cls, "kind": q["kind"], "method": str(method),
              "eval_s": round(time.time() - t0, 1)})
    return m


def main() -> None:
    _init()
    tasks = []
    for qi, q in enumerate(G["queries"]):
        if q["kind"] == "single":
            tasks += [("e1", qi, m) for m in ("A", "A2", "B", "C", "C2")]
        tasks += [("e2", qi, lv) for lv in LEVELS]
    scan = {lv: json.loads((DATA / "exact" / f"l{lv}.json").read_text())["scan_s"] for lv in LEVELS}
    with get_context("fork").Pool(32) as pool:
        res = pool.map(task, tasks, chunksize=1)
    out = DATA / "results"
    out.mkdir(parents=True, exist_ok=True)
    found = {}
    cols = ["exp", "cls", "qid", "kind", "method", "precision@50", "precision@200", "recall@200",
            "cell_precision@1000", "sites", "cells", "latency_s", "rerank_s"]
    for exp in ("e1", "e2"):
        with (out / f"{exp}.csv").open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for m in res:
                if m["exp"] != exp:
                    continue
                if exp == "e1":
                    base = {"A": scan[40], "A2": scan[20], "B": scan[10], "C": scan[40], "C2": scan[20]}[m["method"]]
                    m["latency_s"] = round(base + m["rerank_s"], 2)
                    found.setdefault(m["qid"], {})[m["method"]] = {"found": m["_found"], "top": m["_top_sites"]}
                w.writerow(m)
    write_json(out / "e1-found.json", found)
    for f in ("e1.csv", "e2.csv", "e1-found.json"):
        upload(out / f, f"results/{f}")
    log("done", tasks=len(tasks))


if __name__ == "__main__":
    main()
