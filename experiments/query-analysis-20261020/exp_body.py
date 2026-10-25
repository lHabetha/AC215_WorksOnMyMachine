import json, os, time, urllib.request, sys
import numpy as np
TOK = os.environ.get("SEARCH_INTERNAL_TOKEN", "")
BASE = "http://127.0.0.1:9200"
def post(path, body):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Internal-Token": TOK})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())
def log(*a): print(*a, file=sys.stderr, flush=True)
# background: TX cell-weighted mean of the cluster centroids
B = "/mnt/index/l40-2024/current"
man = json.load(open(B + "/manifest.json"))
C = np.fromfile(B + "/centroids.f32", dtype="<f4").reshape(-1, 64)
cnt = np.fromfile(B + "/US-TX.offsets", dtype="<u8").reshape(-1, 2)[:, 1].astype(np.float64)
bg = (C * cnt[:, None]).sum(0) / cnt.sum()
bg_norm = float(np.linalg.norm(bg)); bhat = bg / bg_norm
log("build", man.get("build_id"), "TX cells", int(cnt.sum()), "|bg|", round(bg_norm, 3))
def unit(v): v = np.asarray(v, np.float64); return v / np.linalg.norm(v)
def frac_above(q, ts=(0.85, 0.88, 0.90, 0.92, 0.94)):
    s = C @ q
    return {str(t): round(float(cnt[s >= t].sum() / cnt.sum()), 5) for t in ts}
def poly_vecs(polys):
    out = {}
    for i in range(0, len(polys), 50):
        r = post("/v1/vectors", {"polygons": polys[i:i+50], "max_cells_per_polygon": 25})
        for it in r["items"]:
            if it["valid"]: out[it["id"]] = (unit(it["vector"]), it["lon"], it["lat"], it["n_cells"])
    return out
def point_vecs(pts):
    out = {}
    for i in range(0, len(pts), 500):
        r = post("/v1/vectors", {"points": pts[i:i+500]})
        for it in r["items"]:
            if it["valid"]: out[it["id"]] = unit(it["vector"])
    return out
def rwy_vecs(items):
    pts = [{"id": f"{it['id']}@{j}", "lon": x, "lat": y} for it in items for j, (x, y) in enumerate(it["points"])]
    pv = point_vecs(pts)
    out = {}
    for it in items:
        vs = [pv[f"{it['id']}@{j}"] for j in range(len(it["points"])) if f"{it['id']}@{j}" in pv]
        if vs:
            x, y = it["points"][len(it["points"]) // 2]
            out[it["id"]] = (unit(np.mean(vs, 0)), x, y, len(vs))
    return out
def mean_q(vs): return unit(np.mean([v[0] for v in vs.values()], 0))
def bgsub(q, a): return unit(q - a * (q @ bhat) * bhat)
def stats_of(vs, q):
    m = np.array([v[0] for v in vs.values()]); pair = m @ m.T
    n = len(m); off = pair[~np.eye(n, dtype=bool)]
    return {"n": n, "mean_pairwise": round(float(off.mean()), 3), "cos_to_mean": [round(float(x), 3) for x in m @ q]}
results = []
def run(name, q, k=100, merge_m=120.0, excl=None, scan=0.004, probe=None, seeds=None, regions=("US-TX",)):
    t = time.time()
    r = post("/v1/search", {"vector": [float(x) for x in q], "regions": list(regions), "k_sites": k, "merge_m": merge_m,
                             "exclude": excl or [], "scan_fraction": scan})
    rec = {"name": name, "merge_m": merge_m, "scan": scan, "ms": round((time.time() - t) * 1e3), "stats": r["stats"],
           "sites": [[s["lon"], s["lat"], s["similarity"], s["cell_count"]] for s in r["sites"]],
           "cos_q_bg": round(float(q @ bhat), 4), "frac_tx_cells_above": frac_above(q)}
    if probe is not None:
        ps = np.array([v for v in probe.values()]) @ q
        rec["probe_cos"] = {"median": round(float(np.median(ps)), 4), "p90": round(float(np.percentile(ps, 90)), 4), "max": round(float(ps.max()), 4), "n": len(ps)}
    if seeds is not None: rec["seed_stats"] = stats_of(seeds, q)
    results.append(rec)
    s = r["sites"]
    log(name, "ms", rec["ms"], "top", s[0]["similarity"] if s else None, "50th", s[49]["similarity"] if len(s) > 49 else None, rec.get("probe_cos"))
def excl_of(vs): return [[v[1], v[2]] for v in vs.values()]

INP = json.loads(INPUT)
# ---------- solar ----------
sa = poly_vecs(INP["solar_agent"]); sb = poly_vecs(INP["solar_big20"]); so = poly_vecs(INP["solar_old"])
sp = point_vecs(INP["solar_probe"])
log("solar vecs", len(sa), len(sb), len(so), "probe", len(sp))
M266 = 800 / 3
q = mean_q(sa)
run("solar_agent_mean_m266", q, merge_m=M266, excl=excl_of(sa), probe=sp, seeds=sa)
run("solar_agent_mean_m800", q, merge_m=800, excl=excl_of(sa), probe=sp)
run("solar_agent_mean_m266_scan5pct", q, merge_m=M266, excl=excl_of(sa), scan=0.05, probe=sp)
for a in (0.5, 1.0):
    run(f"solar_agent_bg{a}_m266", bgsub(q, a), merge_m=M266, excl=excl_of(sa), probe=sp, seeds=sa)
for sid, v in sa.items():
    run(f"solar_agent_single:{sid}", v[0], k=50, merge_m=M266, excl=excl_of(sa), probe=sp)
for tag, vs in (("big20", sb), ("old20", so)):
    q2 = mean_q(vs)
    run(f"solar_{tag}_mean_m266", q2, merge_m=M266, excl=excl_of(vs), probe=sp, seeds=vs)
    run(f"solar_{tag}_bg1.0_m266", bgsub(q2, 1.0), merge_m=M266, excl=excl_of(vs), probe=sp, seeds=vs)
    run(f"solar_{tag}_bg1.0_m800", bgsub(q2, 1.0), merge_m=800, excl=excl_of(vs), probe=sp)
# ---------- airports ----------
ap = point_vecs(INP["air_probe"])
A = {"agent_poly": poly_vecs(INP["air_agent"]), "agent_rwy": rwy_vecs(INP["air_agent_rwy"]),
     "oos_poly": poly_vecs(INP["air_oos_big"]), "oos_rwy": rwy_vecs(INP["air_oos_big_rwy"]),
     "tx_poly": poly_vecs(INP["air_tx_big"]), "tx_rwy": rwy_vecs(INP["air_tx_big_rwy"])}
log("air vecs", {k: len(v) for k, v in A.items()}, "probe", len(ap))
for tag, vs in A.items():
    q3 = mean_q(vs)
    run(f"air_{tag}_mean_m666", q3, merge_m=2000 / 3, excl=excl_of(vs), probe=ap, seeds=vs)
    run(f"air_{tag}_bg1.0_m666", bgsub(q3, 1.0), merge_m=2000 / 3, excl=excl_of(vs), probe=ap, seeds=vs)
run("air_agent_poly_mean_m666_scan5pct", mean_q(A["agent_poly"]), merge_m=2000 / 3, excl=excl_of(A["agent_poly"]), scan=0.05, probe=ap)
# seed vectors for later local analysis
seedvecs = {f"{grp}:{k}": [round(float(x), 5) for x in v[0]] for grp, d in (("solar_agent", sa), ("solar_big20", sb), ("solar_old", so), *A.items()) for k, v in d.items()}
print(json.dumps({"bg_norm": bg_norm, "bhat": [float(x) for x in bhat], "results": results, "seedvecs": seedvecs}))
