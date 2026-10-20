"""Measurements of the search service on the real index (run on eg-core, inside the search container):

    python -m earthgrep_search.bench recall  --regions US-MA US-TX --queries 20
    python -m earthgrep_search.bench latency --regions US-MA US-TX US --queries 10 --repeat 2
    python -m earthgrep_search.bench vectors --points 20 --polygons 10 --repeat 2

recall   planned scan (max(0.4 %, 655,360) cells, the service's defaults) vs the exact scan of every cell of the region,
         in-process with the service's own scan code (Scanner), so it measures the planner, not HTTP. Queries are the
         decoded vectors of random real cells of the region (seeded), as in docs/ms2/index-build.md. recall@K = |planned
         top-K cells ∩ exact top-K cells| / K. Also: site overlap = share of the exact top-100 site ids (best cell ids)
         that the planned top-100 sites contain.
latency  POST /v1/search over HTTP to the running service (default http://127.0.0.1:9200, the container's own port),
         the same random-cell queries per region; reports client and server (stats.ms) times per pass. Drop the page
         cache on the host first for a cold first pass.
vectors  POST /v1/vectors: `points` index cell centres spread over random states (also checks the returned vectors
         equal the decoded index vectors, exactly) and `polygons` squares of 200-800 m around other index cells.
Prints one JSON line per measurement and a summary; the token comes from SEARCH_INTERNAL_TOKEN.
"""

import argparse
import json
import os
import time
from typing import Any

import numpy as np

from earthgrep.aef import DIM, decode
from earthgrep_search.index import Build, Scanner, load_build, plan, resolve_build_dir
from earthgrep_search.settings import SearchSettings
from earthgrep_search.sites import cell_centres, make_sites


def random_cells(build: Build, region: int, n: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """n random (int8 vectors [n, 64], cell ids [n]) of one region, uniform over its cells."""
    raw = np.memmap(build.path / f"{build.regions[region]}.bin", dtype=np.uint8, mode="r")
    cum = np.cumsum(build.counts[region])
    vecs, ids = [], []
    for r in np.sort(rng.choice(int(cum[-1]), n, replace=False)):
        c = int(np.searchsorted(cum, r, side="right"))
        j = int(r - (cum[c - 1] if c else 0))
        off, cnt = int(build.offsets[region, c]), int(build.counts[region, c])
        vecs.append(np.array(raw[off + j * DIM : off + (j + 1) * DIM]).view(np.int8))
        ids.append(int(raw[off + cnt * DIM + j * 8 : off + cnt * DIM + (j + 1) * 8].view("<u8")[0]))
    return np.array(vecs), np.array(ids, dtype=np.uint64)


def emit(rec: dict) -> None:
    print(json.dumps(rec), flush=True)


def load() -> tuple[SearchSettings, Build]:
    s = SearchSettings()
    return s, load_build(resolve_build_dir(s.index_root, s.layer, s.index_build), s.layer)


def cmd_recall(a: argparse.Namespace) -> None:
    s, build = load()
    sc = Scanner(build, a.workers or os.cpu_count() or 1, s.chunk_cells)
    sc.warm_up()
    rng = np.random.default_rng(a.seed)
    summary: list[dict[str, Any]] = []
    try:
        for name in a.regions:
            regions = build.region_index([name])
            src = regions[int(rng.integers(len(regions)))] if name == "US" else regions[0]
            vecs, _ = random_cells(build, src, a.queries, rng)
            Q = decode(vecs)
            t0 = time.time()
            exact, _ = sc.run(plan(build, Q[0], regions, 1.0, 0), Q, top=a.top_cells)
            exact_s = time.time() - t0
            rows = []
            for qi in range(len(Q)):
                p = plan(build, Q[qi], regions, a.scan_fraction, a.min_cells)
                t1 = time.perf_counter()
                ((s_, ids, reg),), _ = sc.run(p, Q[qi : qi + 1], top=a.top_cells)
                ms = (time.perf_counter() - t1) * 1e3
                es, eids, ereg = exact[qi]
                rec: dict[str, Any] = {
                    "region": name,
                    "query": qi,
                    "cells_scanned": p.cells,
                    "clusters": len(p.clusters),
                    "ms": ms,
                }
                for k in a.k:
                    rec[f"recall@{k}"] = len(set(ids[:k].tolist()) & set(eids[:k].tolist())) / k
                names = list(build.regions)
                ps = make_sites(s_, ids, [names[r] for r in reg], k_sites=100, merge_m=120)
                es_ = make_sites(es, eids, [names[r] for r in ereg], k_sites=100, merge_m=120)
                pset = {x["site_id"] for x in ps}
                rec["site_overlap@100"] = sum(x["site_id"] in pset for x in es_) / max(1, len(es_))
                rec["exact_100th_score"] = float(es[min(99, len(es) - 1)])
                emit(rec)
                rows.append(rec)
            out: dict[str, Any] = {
                "summary": "recall",
                "region": name,
                "queries": len(rows),
                "exact_scan_s_all_queries": exact_s,
            }
            out["cells_in_region"] = int(build.counts[regions].sum())
            out["cells_scanned_median"] = int(np.median([r["cells_scanned"] for r in rows]))
            for key in [f"recall@{k}" for k in a.k] + ["site_overlap@100"]:
                vals = [r[key] for r in rows]
                out[key + "_mean"], out[key + "_min"] = round(float(np.mean(vals)), 4), min(vals)
            emit(out)
            summary.append(out)
    finally:
        sc.close()
    ok = all(o[f"recall@{a.k[0]}_mean"] >= 0.95 for o in summary)
    emit({"summary": "recall gate", "target": f"mean recall@{a.k[0]} >= 0.95", "pass": ok})


def _post(client: object, url: str, body: dict, token: str) -> tuple[dict, float]:
    t0 = time.perf_counter()
    r = client.post(url, json=body, headers={"X-Internal-Token": token}, timeout=600)  # ty: ignore[unresolved-attribute]
    ms = (time.perf_counter() - t0) * 1e3
    r.raise_for_status()
    return r.json(), ms


def _pct(vals: list[float]) -> dict:
    v = np.array(vals)
    return {
        "median": round(float(np.median(v)), 1),
        "p90": round(float(np.percentile(v, 90)), 1),
        "max": round(float(v.max()), 1),
    }


def cmd_latency(a: argparse.Namespace) -> None:
    import httpx

    _, build = load()
    token = os.environ.get("SEARCH_INTERNAL_TOKEN", "")
    rng = np.random.default_rng(a.seed)
    queries = {}
    for name in a.regions:
        regions = build.region_index([name])
        qs = []
        for _ in range(a.queries):
            src = regions[int(rng.integers(len(regions)))]
            qs.append(decode(random_cells(build, src, 1, rng)[0])[0])
        queries[name] = qs
    with httpx.Client() as client:
        for rep in range(a.repeat):
            for name, qs in queries.items():
                cms, sms = [], []
                for qi, q in enumerate(qs):
                    body = {"vector": q.tolist(), "regions": [name], "k_sites": 100}
                    res, ms = _post(client, f"{a.url}/v1/search", body, token)
                    st = res["stats"]
                    emit(
                        {"pass": rep + 1, "region": name, "query": qi, "client_ms": round(ms, 1)}
                        | st
                        | {"regions": len(st["regions"]), "sites": len(res["sites"])}
                    )
                    cms.append(ms)
                    sms.append(st["ms"])
                emit(
                    {
                        "summary": "latency",
                        "pass": rep + 1,
                        "region": name,
                        "queries": len(qs),
                        "client_ms": _pct(cms),
                        "server_ms": _pct(sms),
                    }
                )


def cmd_vectors(a: argparse.Namespace) -> None:
    import httpx

    _, build = load()
    token = os.environ.get("SEARCH_INTERNAL_TOKEN", "")
    rng = np.random.default_rng(a.seed)
    served = build.region_index(["US"])
    weights = build.counts[served].sum(1) / build.counts[served].sum()

    def cells(n: int) -> tuple[np.ndarray, np.ndarray]:
        vs, ids = [], []
        for r in rng.choice(served, n, p=weights):
            v, i = random_cells(build, int(r), 1, rng)
            vs.append(v[0])
            ids.append(i[0])
        return np.array(vs), np.array(ids, dtype=np.uint64)

    pv, pids = cells(a.points)
    plon, plat, _ = cell_centres(pids)
    _, gids = cells(a.polygons)
    glon, glat, _ = cell_centres(gids)
    points = [
        {"id": f"p{i}", "lon": float(x), "lat": float(y)} for i, (x, y) in enumerate(zip(plon, plat, strict=True))
    ]
    polygons = []
    for i, (x, y) in enumerate(zip(glon, glat, strict=True)):
        h = float(rng.uniform(100, 400))  # half side, m
        dx, dy = h / (111_320 * np.cos(np.radians(y))), h / 111_320
        ring = [[x - dx, y - dy], [x + dx, y - dy], [x + dx, y + dy], [x - dx, y + dy], [x - dx, y - dy]]
        polygons.append({"id": f"g{i}", "geometry": {"type": "Polygon", "coordinates": [ring]}})
    expected = decode(pv)
    with httpx.Client() as client:
        for rep in range(a.repeat):
            for kind, body in (("points", {"points": points}), ("polygons", {"polygons": polygons})):
                res, ms = _post(client, f"{a.url}/v1/vectors", body, token)
                rec: dict[str, Any] = {"pass": rep + 1, "kind": kind, "n": len(res["items"]), "client_ms": round(ms, 1)}
                rec |= {"valid": sum(i["valid"] for i in res["items"]), "server": res.get("stats")}
                if kind == "points":
                    got = np.array([i["vector"] if i["valid"] else [np.nan] * DIM for i in res["items"]], np.float32)
                    rec["equal_to_index"] = int((got == expected).all(axis=1).sum())
                else:
                    rec["n_cells"] = [i["n_cells"] for i in res["items"]]
                emit(rec)


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m earthgrep_search.bench", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("recall")
    r.add_argument("--regions", nargs="+", default=["US-MA", "US-TX"])
    r.add_argument("--queries", type=int, default=20)
    r.add_argument("--k", type=int, nargs="+", default=[50, 100])
    r.add_argument("--scan-fraction", type=float, default=0.004)
    r.add_argument("--min-cells", type=int, default=655_360)
    r.add_argument("--top-cells", type=int, default=20_000)
    r.add_argument("--workers", type=int, default=0)
    l_ = sub.add_parser("latency")
    l_.add_argument("--regions", nargs="+", default=["US-MA", "US-TX", "US"])
    l_.add_argument("--queries", type=int, default=10)
    l_.add_argument("--repeat", type=int, default=2)
    v = sub.add_parser("vectors")
    v.add_argument("--points", type=int, default=20)
    v.add_argument("--polygons", type=int, default=10)
    v.add_argument("--repeat", type=int, default=2)
    for p in (r, l_, v):
        p.add_argument("--seed", type=int, default=20261020)
    for p in (l_, v):
        p.add_argument("--url", default="http://127.0.0.1:9200")
    a = ap.parse_args()
    {"recall": cmd_recall, "latency": cmd_latency, "vectors": cmd_vectors}[a.cmd](a)


if __name__ == "__main__":
    main()
