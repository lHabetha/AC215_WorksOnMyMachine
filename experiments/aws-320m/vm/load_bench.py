"""Load test of a running search service (POST /v1/search) on one build: cold, warm, and rising concurrency.

Per region set:
  cold     page cache dropped before each of `--cold` single queries (first-query latency after a boot or eviction)
  warm     each query once (fills the cache), then the same queries again one at a time
  c=N      N clients in parallel, max(32, 4N) requests, until errors > 5 % or p99 > `--p99-limit` s
Queries are decoded vectors of random real cells of the build (seeded), the service's default scan rule.
`--exact-us`: one exact scan of every cell of all states (scan_fraction 1), the worst single request.
One JSON line per request and one summary per phase; dropping the cache needs passwordless sudo.
"""

import argparse
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import numpy as np

from earthgrep.aef import decode
from earthgrep_search.bench import random_cells
from earthgrep_search.index import load_build, resolve_build_dir


DROP = True


def drop_cache() -> None:
    if not DROP:
        return
    subprocess.run(["sudo", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"], check=True)


def pct(v: list[float]) -> dict:
    if not v:
        return {}
    a = np.array(v)
    return {k: round(float(np.percentile(a, q)), 1) for k, q in (("p50", 50), ("p90", 90), ("p99", 99), ("max", 100))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--index-dir", type=Path, required=True)
    ap.add_argument("--layer", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--regions", nargs="+", default=["US-RI", "US-MA", "US-TX", "US"])
    ap.add_argument("--queries", type=int, default=32)
    ap.add_argument("--cold", type=int, default=5)
    ap.add_argument("--levels", type=int, nargs="+", default=[1, 4, 16, 64, 128, 256])
    ap.add_argument("--p99-limit", type=float, default=30.0)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--exact-us", action="store_true")
    ap.add_argument("--seed", type=int, default=20261026)
    ap.add_argument("--no-drop-cache", action="store_true", help="laptop smoke test: no sudo")
    a = ap.parse_args()
    global DROP
    DROP = not a.no_drop_cache

    build = load_build(resolve_build_dir(a.index_dir, a.layer), a.layer)
    rng = np.random.default_rng(a.seed)
    out = a.out.open("a")

    def emit(rec: dict) -> None:
        out.write(json.dumps(rec) + "\n")
        out.flush()
        if "summary" in rec:
            print(json.dumps(rec), flush=True)

    client = httpx.Client(timeout=a.timeout, limits=httpx.Limits(max_connections=1024, max_keepalive_connections=1024))

    def call(q: np.ndarray, region: str, phase: str, extra: dict | None = None) -> dict:
        body = {"vector": q.tolist(), "regions": [region], "k_sites": 100} | (extra or {})
        t0 = time.perf_counter()
        try:
            r = client.post(f"{a.url}/v1/search", json=body)
            ms = (time.perf_counter() - t0) * 1e3
            rec = {"status": r.status_code, "client_ms": round(ms, 1)}
            if r.status_code == 200:
                st = r.json()["stats"]
                rec |= {"server_ms": st["ms"], "cells": st["cells_scanned"], "bytes": st["bytes_read"]}
        except httpx.HTTPError as exc:
            rec = {"status": "error", "error": type(exc).__name__, "client_ms": round((time.perf_counter() - t0) * 1e3, 1)}
        rec |= {"region": region, "phase": phase}
        emit(rec)
        return rec

    def summarise(region: str, phase: str, recs: list[dict], wall: float, conc: int) -> dict:
        ok = [r for r in recs if r["status"] == 200]
        s = {
            "summary": "load",
            "layer": a.layer,
            "region": region,
            "phase": phase,
            "concurrency": conc,
            "requests": len(recs),
            "errors": len(recs) - len(ok),
            "qps": round(len(ok) / wall, 2) if wall else None,
            "client_ms": pct([r["client_ms"] for r in ok]),
            "server_ms": pct([r["server_ms"] for r in ok]),
            "cells_scanned_median": int(np.median([r["cells"] for r in ok])) if ok else None,
            "MB_read_median": round(float(np.median([r["bytes"] for r in ok])) / 1e6, 1) if ok else None,
        }
        emit(s)
        return s

    for region in a.regions:
        regions = build.region_index([region])
        qs = [decode(random_cells(build, regions[int(rng.integers(len(regions)))], 1, rng)[0])[0] for _ in range(a.queries)]

        recs = []
        for q in qs[: a.cold]:
            drop_cache()
            recs.append(call(q, region, "cold"))
        summarise(region, "cold", recs, sum(r["client_ms"] for r in recs) / 1e3, 1)

        for q in qs:
            call(q, region, "fill")
        t0 = time.time()
        recs = [call(q, region, "warm") for q in qs]
        summarise(region, "warm", recs, time.time() - t0, 1)

        for c in a.levels:
            n = max(32, 4 * c)
            work = [qs[i % len(qs)] for i in range(n)]
            t0 = time.time()
            with ThreadPoolExecutor(c) as ex:
                recs = list(ex.map(lambda q, r=region, cc=c: call(q, r, f"c{cc}"), work))
            s = summarise(region, f"c{c}", recs, time.time() - t0, c)
            if s["errors"] > 0.05 * n or (s["client_ms"].get("p99", 0) > a.p99_limit * 1e3):
                emit({"summary": "limit", "region": region, "concurrency": c, "reason": "errors or p99", "at": s})
                break

    if a.exact_us:
        client.timeout = httpx.Timeout(3600.0)
        regions = build.region_index(["US"])
        q = decode(random_cells(build, regions[0], 1, rng)[0])[0]
        drop_cache()
        t0 = time.time()
        rec = call(q, "US", "exact", {"scan_fraction": 1.0, "min_cells": 0})
        summarise("US", "exact", [rec], time.time() - t0, 1)


if __name__ == "__main__":
    main()
