"""Bench tools for the v2 scan (P19): E1 sets n, E2 measures recall. Run on the search box inside the search container
(it uses the service's settings and scan code in-process, with its own scan processes):

    python -m earthgrep_search.bench_v2 latency --regions US-MA US-TX US ALL --cells 1e6 2e6 4e6 8e6 16e6 32e6 \
        --users 1 2 4 --queries 8 --drop-caches > e1.jsonl
    python -m earthgrep_search.bench_v2 fit e1.jsonl --target-ms 500
    python -m earthgrep_search.bench_v2 recall --vectors golf_ma.npy --regions US-MA --rules base lr --k 100 500

latency  for each scope and scanned-cell count: `users` threads at once, each running scanv2.find_sites on a random
         real cell's vector (k_sites 100 by default); also the rule itself (`--rules base lr`: the cells the service
         would scan). One JSON line per query: scope, cells_scanned, users, pass (cold = first after dropping the page
         cache, warm = repeat), ms. --drop-caches needs root on the host (writes /proc/sys/vm/drop_caches); without it
         every pass is reported as warm-ish and says so.
fit      least squares ms = a + cells / rate on the latency lines (per pass kind and users, p90 over queries per
         point), then n = the largest cell count whose fitted p90 stays under --target-ms (rounded down to 0.5 M).
recall   for given query vectors (.npy [m, 64] or JSON list / {"vectors": [...]}) in a scope (regions or
         --scope-id): the exact top-K cells vs the v2 scan at each rule (and --cells budgets); recall@K and the share
         of the exact top-K places found.
"""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from earthgrep.aef import decode
from earthgrep.search_v2 import ScanRule
from earthgrep_search import scanv2
from earthgrep_search.bench import random_cells
from earthgrep_search.index import Build, Scanner, load_build, resolve_build_dir
from earthgrep_search.scopes import ScopeStore
from earthgrep_search.settings import SearchSettings


def emit(rec: dict) -> None:
    print(json.dumps(rec), flush=True)


def open_index(a: argparse.Namespace) -> tuple[SearchSettings, Build, Scanner]:
    s = SearchSettings()
    layer = a.layer or s.layer
    build = load_build(resolve_build_dir(s.index_root, layer, s.index_build if layer == s.layer else None), layer)
    sc = Scanner(build, a.workers or s.workers or os.cpu_count() or 1, s.chunk_cells)
    sc.warm_up()
    return s, build, sc


def scope_for(s: SearchSettings, build: Build, name: str) -> scanv2.Scope:
    """A scope by name: a stored scope id (sc-...) or region names joined by '+' (US-MA, US, ALL, US-MA+US-RI)."""
    if name.startswith("sc-"):
        got = ScopeStore(s.scopes_root, s.scope_max_cells, s.scope_max_read_cells).get(build, name)
        if got is None:
            raise SystemExit(f"unknown scope {name} for {build.layer} under {s.scopes_root}")
        return got[1]
    return scanv2.region_scope(build, build.region_index(name.split("+")))


def queries(build: Build, scope: scanv2.Scope, n: int, rng: np.random.Generator) -> np.ndarray:
    """Decoded vectors of n random cells of the scope's regions (weighted by their cells)."""
    w = scope.counts.sum(1) / max(1, scope.cells)
    regions = rng.choice(scope.regions, n, p=w)
    return np.concatenate([decode(random_cells(build, int(r), 1, rng)[0]) for r in regions])


def drop_caches() -> bool:
    try:
        os.sync()
        Path("/proc/sys/vm/drop_caches").write_text("3\n")
        return True
    except OSError:
        return False


def run_point(
    build: Build, sc: Scanner, scope: scanv2.Scope, Q: np.ndarray, cells: int, users: int, a: argparse.Namespace
) -> list[dict]:
    """`users` threads at once, a.queries scans each; (cells_scanned, ms) per scan."""

    def one(q: np.ndarray) -> dict:
        t0 = time.perf_counter()
        res = scanv2.find_sites(build, sc, scope, q, cells=cells, k_sites=a.k_sites, top=a.top)
        return {"cells_scanned": res.stats["cells_scanned"], "ms": round((time.perf_counter() - t0) * 1e3, 1)}

    with ThreadPoolExecutor(users) as ex:
        return list(ex.map(one, Q[: a.queries * users]))


def cmd_latency(a: argparse.Namespace) -> None:
    s, build, sc = open_index(a)
    rng = np.random.default_rng(a.seed)
    try:
        for name in a.regions:
            scope = scope_for(s, build, name)
            Q = queries(build, scope, a.queries * max(a.users), rng)
            points = [(None, int(c)) for c in a.cells]
            points += [(r, scanv2.budget(ScanRule(r), scope.cells, s.scan_n_cells, 0, 0)) for r in a.rules]
            for rule, cells in points:
                for users in a.users:
                    for p in range(a.passes):
                        cold = p == 0 and a.drop_caches and drop_caches()
                        kind = "cold" if cold else ("warm" if p else "first")
                        head = {"scope": name, "cells_in_scope": scope.cells, "cells": cells, "rule": rule}
                        for rec in run_point(build, sc, scope, Q, cells, users, a):
                            emit(head | rec | {"users": users, "pass": kind})
    finally:
        sc.close()


def fit(lines: list[dict], target_ms: float) -> list[dict]:
    """Per (pass, users): ms = a + cells / rate through one point per (scope, asked cells) = (mean cells scanned, p90
    ms of its scans); n = the largest cell count whose fitted p90 stays under target_ms."""
    out = []
    groups: dict[tuple[str, int], dict[tuple, list[tuple[float, float]]]] = {}
    for r in lines:
        if "ms" in r and "cells_scanned" in r:
            point = (r.get("scope"), r.get("cells"), r.get("rule"))
            groups.setdefault((r["pass"], r["users"]), {}).setdefault(point, []).append((r["cells_scanned"], r["ms"]))
    for (kind, users), pts in sorted(groups.items()):
        x = np.array([np.mean([c for c, _ in v]) for v in pts.values()])
        y = np.array([np.percentile([m for _, m in v], 90) for v in pts.values()])
        if len(set(x.tolist())) < 2:
            continue
        slope, a0 = np.polyfit(x, y, 1)
        # + 1e-3 cells: a fit that lands exactly on a 500k step (float error 8,999,999.99...) still counts as that step
        n = int(max(0.0, (target_ms - a0) / slope + 1e-3) // 500_000 * 500_000) if slope > 0 else None
        rate = round(1e3 / slope) if slope > 0 else None
        out.append(
            {"fit": kind, "users": users, "fixed_ms": round(a0, 1), "cells_per_s": rate, "points": len(x)}
            | {"target_ms": target_ms, "n": n}
        )
    return out


def cmd_fit(a: argparse.Namespace) -> None:
    lines = [json.loads(x) for x in Path(a.file).read_text().splitlines() if x.strip().startswith("{")]
    for rec in fit(lines, a.target_ms):
        emit(rec)


def load_vectors(path: str) -> np.ndarray:
    if path.endswith(".npy"):
        v = np.load(path)
    else:
        raw = json.loads(Path(path).read_text())
        v = np.array(raw["vectors"] if isinstance(raw, dict) else raw, np.float32)
    v = np.atleast_2d(v).astype(np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def cmd_recall(a: argparse.Namespace) -> None:
    s, build, sc = open_index(a)
    Q = load_vectors(a.vectors)
    kmax = max(a.k)
    try:
        for name in a.regions:
            scope = scope_for(s, build, name)
            budgets = [(r, scanv2.budget(ScanRule(r), scope.cells, s.scan_n_cells, 0, 0)) for r in a.rules]
            budgets += [(None, int(c)) for c in a.cells]
            summary: dict[Any, list[dict]] = {}
            for qi, q in enumerate(Q):
                exact = scanv2.find_sites(build, sc, scope, q, cells=scope.cells, k_sites=kmax, top=a.top)
                ex_ids = exact.best[1]
                ex_sites = {x["site_id"] for x in exact.sites}
                for rule, cells in budgets:
                    res = scanv2.find_sites(build, sc, scope, q, cells=cells, k_sites=kmax, top=a.top)
                    rec: dict[str, Any] = {"scope": name, "query": qi, "rule": rule, "cells": cells}
                    rec["cells_scanned"] = res.stats["cells_scanned"]
                    for k in a.k:
                        rec[f"recall@{k}"] = len(set(res.best[1][:k].tolist()) & set(ex_ids[:k].tolist())) / k
                    got = {x["site_id"] for x in res.sites}
                    rec["places_found"] = len(got & ex_sites) / max(1, len(ex_sites))
                    emit(rec)
                    summary.setdefault((rule, cells), []).append(rec)
            for (rule, cells), recs in summary.items():
                out: dict[str, Any] = {"summary": "recall", "scope": name, "rule": rule, "cells": cells}
                for key in [f"recall@{k}" for k in a.k] + ["places_found"]:
                    out[key + "_mean"] = round(float(np.mean([r[key] for r in recs])), 4)
                emit(out | {"queries": len(recs), "cells_in_scope": scope.cells})
    finally:
        sc.close()


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m earthgrep_search.bench_v2", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lat = sub.add_parser("latency")
    lat.add_argument("--regions", nargs="+", default=["US-MA", "US-TX", "US"])
    lat.add_argument("--cells", nargs="*", type=float, default=[1e6, 2e6, 4e6, 8e6, 16e6, 32e6])
    lat.add_argument("--rules", nargs="*", default=["base", "lr"], choices=["base", "lr"])
    lat.add_argument("--users", nargs="+", type=int, default=[1, 2, 4])
    lat.add_argument("--queries", type=int, default=5)
    lat.add_argument("--passes", type=int, default=2)
    lat.add_argument("--drop-caches", action="store_true")
    lat.add_argument("--k-sites", type=int, default=100)
    f = sub.add_parser("fit")
    f.add_argument("file")
    f.add_argument("--target-ms", type=float, default=500)
    rec = sub.add_parser("recall")
    rec.add_argument("--vectors", required=True)
    rec.add_argument("--regions", nargs="+", default=["US-MA"])
    rec.add_argument("--rules", nargs="*", default=["base", "lr"], choices=["base", "lr"])
    rec.add_argument("--cells", nargs="*", type=float, default=[])
    rec.add_argument("--k", type=int, nargs="+", default=[100, 500])
    for p in (lat, rec):
        p.add_argument("--layer", default=None)
        p.add_argument("--workers", type=int, default=0)
        p.add_argument("--top", type=int, default=20_000)
        p.add_argument("--seed", type=int, default=20261029)
    a = ap.parse_args()
    {"latency": cmd_latency, "fit": cmd_fit, "recall": cmd_recall}[a.cmd](a)


if __name__ == "__main__":
    main()
