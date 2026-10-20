import json, os, urllib.request, sys
import numpy as np
TOK = os.environ.get("SEARCH_INTERNAL_TOKEN", ""); BASE = "http://127.0.0.1:9200"
def post(path, body):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Internal-Token": TOK})
    with urllib.request.urlopen(req, timeout=600) as r: return json.loads(r.read())
def log(*a): print(*a, file=sys.stderr, flush=True)
B = "/mnt/index/l40-2024/current"
man = json.load(open(B + "/manifest.json"))
C = np.fromfile(B + "/centroids.f32", dtype="<f4").reshape(-1, 64).astype(np.float64)
Cu = C / np.linalg.norm(C, axis=1, keepdims=True)
served = man.get("served_regions") or [r for r in man["regions"] if r != "US-NONE"]
def counts(region):
    regs = served if region == "US" else [region]
    tot = np.zeros(len(C))
    for r in regs:
        p = f"{B}/{r}.offsets"
        if os.path.exists(p): tot += np.fromfile(p, dtype="<u8").reshape(-1, 2)[:, 1].astype(np.float64)
    return tot
def unit(v): v = np.asarray(v, np.float64); return v / np.linalg.norm(v)
def vecs(points=(), polygons=()):
    out = {}
    pts, pol = list(points), list(polygons)
    groups = {}
    for p in pts: groups.setdefault(str(p["id"]).split("#")[0], []).append(p)
    for g in groups.values():
        try:
            items = post("/v1/vectors", {"points": g})["items"]
        except Exception as e:
            log("points failed", repr(e)[:120]); continue
        for it in items:
            if it["valid"]: out[it["id"]] = unit(it["vector"])
    for p in pol:
        try:
            items = post("/v1/vectors", {"polygons": [p], "max_cells_per_polygon": 25})["items"]
        except Exception as e:
            log("polygon failed", p["id"], repr(e)[:120]); continue
        for it in items:
            if it["valid"]: out[it["id"]] = unit(it["vector"])
    return out
INP = json.loads(INPUT)
res = {}
for rid, d in INP.items():
    cnt = counts(d["region"]); w = cnt / cnt.sum()
    bg = (C * cnt[:, None]).sum(0) / cnt.sum(); bhat = unit(bg)
    sv = vecs(d["seed_points"], d["seed_polygons"])
    S = np.array(list(sv.values())); q = unit(S.mean(0))
    pair = (S @ S.T)[np.triu_indices(len(S), 1)]
    pv = vecs(d["probes"])
    P = np.array(list(pv.values()))
    ps = P @ q
    # per probe object means (object-level coherence)
    objs = {}
    for k, v in pv.items(): objs.setdefault(k.split("#")[0], []).append(v)
    O = np.array([unit(np.mean(v, 0)) for v in objs.values()])
    opair = (O @ O.T)[np.triu_indices(len(O), 1)]
    tgt = unit(P.mean(0))
    cs = Cu @ q
    def share_above(t): return float(w[cs >= t].sum())
    med = float(np.median(ps))
    res[rid] = {"region": d["region"], "n_seeds": len(S), "seed_pair": round(float(pair.mean()), 3),
                "cos_q_bg": round(float(q @ bhat), 3), "bg_norm": round(float(np.linalg.norm(bg)), 3),
                "probe_n": len(P), "probe_med": round(med, 3), "probe_p10": round(float(np.percentile(ps, 10)), 3),
                "probe_p90": round(float(np.percentile(ps, 90)), 3),
                "target_cos_bg": round(float(tgt @ bhat), 3),
                "probe_cell_cos_bg_med": round(float(np.median(P @ bhat)), 3),
                "probe_obj_pair": round(float(opair.mean()), 3),
                "seed_to_target": round(float(q @ tgt), 3),
                "share_region_ge_probe_med": round(share_above(med), 5),
                "share_region_ge_s50": round(share_above(d["s50"]), 5)}
    log(rid, res[rid])
print(json.dumps(res))
