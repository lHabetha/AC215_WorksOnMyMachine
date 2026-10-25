import json, os, time, urllib.request, sys
import numpy as np
TOK = os.environ.get("SEARCH_INTERNAL_TOKEN", ""); BASE = "http://127.0.0.1:9200"
def post(path, body):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Internal-Token": TOK})
    with urllib.request.urlopen(req, timeout=600) as r: return json.loads(r.read())
def log(*a): print(*a, file=sys.stderr, flush=True)
B = "/mnt/index/l40-2024/current"
C = np.fromfile(B + "/centroids.f32", dtype="<f4").reshape(-1, 64).astype(np.float64)
cnt = np.fromfile(B + "/US-TX.offsets", dtype="<u8").reshape(-1, 2)[:, 1].astype(np.float64)
bg = (C * cnt[:, None]).sum(0) / cnt.sum(); bhat = bg / np.linalg.norm(bg)
rng = np.random.default_rng(0)
negs = C[rng.choice(len(C), 6000, p=cnt / cnt.sum())]; negs /= np.linalg.norm(negs, axis=1, keepdims=True)
def unit(v): v = np.asarray(v, np.float64); return v / np.linalg.norm(v)
def seed_cells(items):
    pts = [{"id": f"{i}@{j}", "lon": x, "lat": y} for i, it in enumerate(items) for j, (x, y) in enumerate(it["points"])]
    vec = {}
    for k in range(0, len(pts), 500):
        for it in post("/v1/vectors", {"points": pts[k:k+500]})["items"]:
            if it["valid"]: vec[it["id"]] = unit(it["vector"])
    out = []
    for i, it in enumerate(items):
        vs = [vec[f"{i}@{j}"] for j in range(len(it["points"])) if f"{i}@{j}" in vec]
        if vs:
            x, y = it["points"][len(it["points"]) // 2]
            out.append({"id": it["id"], "cells": np.array(vs), "lon": x, "lat": y})
    return out
def bgsub(q, a): return unit(q - a * (q @ bhat) * bhat)
def consensus(seeds, keep=0.4):
    kept = []
    for i, s in enumerate(seeds):
        others = np.vstack([t["cells"] for j, t in enumerate(seeds) if j != i])
        score = (s["cells"] @ others.T).mean(1)
        n = max(1, int(round(keep * len(score))))
        kept.append(s["cells"][np.argsort(-score)[:n]])
    return kept
def probe(pos, l2=1e-3, iters=800, lr=2.0):
    X = np.vstack([pos, negs]); y = np.r_[np.ones(len(pos)), np.zeros(len(negs))]
    w_s = np.where(y == 1, 0.5 / len(pos), 0.5 / len(negs))
    w = np.zeros(64); b = 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(X @ w + b))); g = (p - y) * w_s
        w -= lr * (X.T @ g + l2 * w); b -= lr * g.sum()
    return unit(w)
results = []
def run(name, q, excl, merge_m, k=100):
    r = post("/v1/search", {"vector": [float(x) for x in q], "regions": ["US-TX"], "k_sites": k, "merge_m": merge_m, "exclude": excl})
    results.append({"name": name, "sites": [[s["lon"], s["lat"], s["similarity"], s["cell_count"]] for s in r["sites"]], "cos_q_bg": round(float(q @ bhat), 4)})
    log(name, round(float(q @ bhat), 3), r["sites"][0]["similarity"] if r["sites"] else None)
INP = json.loads(INPUT)
for grp, items in INP.items():
    merge_m = 800 / 3 if grp.startswith("solar") else 2000 / 3
    seeds = seed_cells(items); excl = [[s["lon"], s["lat"]] for s in seeds]
    means = [unit(s["cells"].mean(0)) for s in seeds]
    q = unit(np.mean(means, 0))
    run(f"{grp}|mean", q, excl, merge_m)
    for a in (0.25, 0.5, 0.75): run(f"{grp}|bg{a}", bgsub(q, a), excl, merge_m)
    cons = consensus(seeds); qc = unit(np.mean([unit(c.mean(0)) for c in cons], 0))
    run(f"{grp}|consensus", qc, excl, merge_m)
    run(f"{grp}|consensus_bg0.5", bgsub(qc, 0.5), excl, merge_m)
    run(f"{grp}|probe_all", probe(np.vstack([s["cells"] for s in seeds])), excl, merge_m)
    run(f"{grp}|probe_cons", probe(np.vstack(cons)), excl, merge_m)
    run(f"{grp}|cellmean", unit(np.vstack([s["cells"] for s in seeds]).mean(0)), excl, merge_m)
    for i, m in enumerate(means): run(f"{grp}|single:{i}", m, excl, merge_m, k=50)
    for i, m in enumerate(means): run(f"{grp}|single_bg0.5:{i}", bgsub(m, 0.5), excl, merge_m, k=50)
print(json.dumps({"results": results}))
