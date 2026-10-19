"""ANN benchmark (feasibility test 7, docs/decisions.md D3): recall and latency of FAISS indexes against exact search
on one layer, plus build time and size. Writes results.json and report.md to data/runs/{run_id}/.

Query groups, reported separately because they behave very differently:
- prototype: normalised mean of the test-4 solar seeds inside the layer, plus each leave-one-out mean. This is how
  search queries (a mean of seed vectors), and its neighbours are spread over many sites, so it is the hard case.
- seed: the single cell under each chip-checked test-4 seed (experiments/first-tests/test4_seed_search.py).
- random: cells drawn uniformly from the valid cells (each finds itself; dense neighbourhoods, the easy case).

recall@k = |ANN top-k  intersect  exact top-k| / k. Every k is a separate search with that k, so the re-rank pool
(rerank * k candidates) is what a real request of that size gets.
"""

import json
import platform
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from earthgrep.links import esri_chip_url, gmaps_link
from earthgrep.runlog import get_logger
from earthgrep_index import ann
from earthgrep_index.exact import ExactIndex
from earthgrep_index.layerview import Hits, LayerView, dequantise_rows

log = get_logger("eval")
GROUPS = ("prototype", "seed", "random")

# experiments/first-tests/test4_seed_search.py; positions checked against Esri chips in the test-4 report
TEST4_SEEDS = [
    ("Topaz Solar Farm, CA", 35.3795, -120.0607),
    ("California Valley Solar Ranch, CA", 35.36875, -120.03263),
    ("Antelope Valley / Solar Star area, CA", 34.8343, -118.3926),
    ("small array near Edwards AFB, CA", 35.02344, -118.02206),
    ("Desert Sunlight, CA", 33.82907, -115.39675),
    ("Copper Mountain, NV", 35.77917, -114.98947),
    ("Mesquite Solar, AZ", 33.34250, -112.92950),
    ("Agua Caliente, AZ", 32.96678, -113.49126),
]


@dataclass
class Query:
    name: str
    group: str
    vector: np.ndarray = field(repr=False)


@dataclass
class Row:
    factory: str
    nprobe: int
    rerank: int
    recall: dict[str, dict[int, float]]  # group -> k -> mean recall
    p50_ms: dict[int, float]  # k -> latency over all queries
    p95_ms: dict[int, float]
    cold_ms: float = float("nan")


def _unit(v: np.ndarray) -> np.ndarray:
    return (v / np.linalg.norm(v)).astype(np.float32)


def make_queries(layer: LayerView, n_random: int, seed: int = 0) -> list[Query]:
    queries, seeds = [], []
    for name, lat, lon in TEST4_SEEDS:
        try:
            internal = layer.locate(lat, lon)
        except ValueError:
            continue
        v = dequantise_rows(layer.gather(np.array([internal])))[0]
        if np.linalg.norm(v) > 1.5:  # masked cell (all -128)
            continue
        seeds.append((name, _unit(v)))
        queries.append(Query(name, "seed", seeds[-1][1]))
    if len(seeds) >= 2:
        vecs = np.array([v for _, v in seeds])
        queries.append(Query(f"mean of {len(seeds)} test-4 seeds", "prototype", _unit(vecs.mean(0))))
    if len(seeds) >= 3:
        for i, (name, _) in enumerate(seeds):
            queries.append(Query(f"mean without {name}", "prototype", _unit(np.delete(vecs, i, axis=0).mean(0))))
    rng = np.random.default_rng(seed)
    weights = np.array([t.valid_cells for t in layer.tiles], float)
    for t in rng.choice(len(layer.tiles), size=n_random, p=weights / weights.sum()):
        off = rng.choice(layer.valid_offsets(int(t)))
        v = dequantise_rows(layer.vectors(int(t))[[off]])[0]
        queries.append(Query(f"random {int(t)}:{int(off)}", "random", _unit(v)))
    return queries


def _timed(search: Callable[[np.ndarray, int], Hits], q: np.ndarray, k: int) -> tuple[Hits, float]:
    t = time.perf_counter()
    hits = search(q, k)
    return hits, (time.perf_counter() - t) * 1000


def _recall(a: Hits, b: Hits, k: int) -> float:
    return len(np.intersect1d(a.ids[:k], b.ids[:k])) / max(1, min(k, len(b.ids)))


def _mean(values: list[float]) -> float:
    return round(float(np.mean(values)), 4) if values else float("nan")


def run_benchmark(
    layer: LayerView,
    index_root: Path,
    factories: list[str],
    nprobes: list[int],
    reranks: list[int],
    ks: list[int],
    n_random: int,
    rebuild: bool = False,
    niter: int = ann.KMEANS_NITER,
    mmap: bool = True,
) -> dict:
    queries = make_queries(layer, n_random)
    exact = ExactIndex(layer)
    exact.search(queries[0].vector, max(ks))  # warm the page cache before timing
    truth, exact_ms = [], []
    for q in queries:
        hits, ms = _timed(exact.search, q.vector, max(ks))  # top-max(k) contains every smaller top-k
        truth.append(hits)
        exact_ms.append(ms)
    log.info("exact done", extra={"queries": len(queries), "p50_ms": round(float(np.median(exact_ms)), 1)})

    builds, rows = {}, []
    for factory in factories:
        out = index_root / ann.slug(factory)
        if rebuild or not (out / "manifest.json").exists():
            ann.build(layer, out, factory, niter=niter)
        manifest = json.loads((out / "manifest.json").read_text())
        builds[factory] = {
            "seconds": manifest["seconds"],
            "bytes": sum(z["bytes"] for z in manifest["zones"].values()),
            "zones": manifest["zones"],
        }
        for rerank in reranks:
            for nprobe in nprobes:
                idx = ann.FaissIndex(layer, out, nprobe=nprobe, rerank=rerank, mmap=mmap)
                _, cold_ms = _timed(idx.search, queries[0].vector, max(ks))  # first query: cold lists (if not cached)
                rec = {g: {k: [] for k in ks} for g in GROUPS}
                ms = {k: [] for k in ks}
                for k in ks:
                    for q, t in zip(queries, truth, strict=True):
                        hits, dt = _timed(idx.search, q.vector, k)
                        ms[k].append(dt)
                        rec[q.group][k].append(_recall(hits, t, k))
                rows.append(
                    Row(
                        factory,
                        nprobe,
                        rerank,
                        {g: {k: _mean(v) for k, v in by_k.items()} for g, by_k in rec.items()},
                        {k: round(float(np.percentile(v, 50)), 2) for k, v in ms.items()},
                        {k: round(float(np.percentile(v, 95)), 2) for k, v in ms.items()},
                        round(cold_ms, 1),
                    )
                )
                log.info("config", extra=asdict(rows[-1]))

    # Top hits of the all-seed prototype (exact), so the numbers can be checked by eye.
    sample = []
    proto = [i for i, q in enumerate(queries) if q.group == "prototype"]
    if proto:
        q_hits = truth[proto[0]]
        top = q_hits.ids[:10]
        lat, lon = layer.latlon(top)
        sample = [
            {
                "rank": i + 1,
                "score": round(float(s), 4),
                "lat": round(float(la), 5),
                "lon": round(float(lo), 5),
                "maps": gmaps_link(float(la), float(lo)),
                "chip": esri_chip_url(float(la), float(lo), half_km=0.6),
            }
            for i, (s, la, lo) in enumerate(zip(q_hits.scores[:10], lat, lon, strict=True))
        ]
    counts = {g: sum(q.group == g for q in queries) for g in GROUPS}
    return {
        "layer": {
            "dir": str(layer.layer_dir),
            "level_m": layer.level_m,
            "tiles": len(layer.tiles),
            "valid_cells": layer.n_valid,
            "int8_bytes": layer.n_valid * 64,
        },
        "machine": {"platform": platform.platform(), "processor": platform.processor()},
        "queries": {"counts": counts, "names": [q.name for q in queries if q.group != "random"], "ks": ks},
        "exact_ms": {"p50": round(float(np.median(exact_ms)), 1), "p95": round(float(np.percentile(exact_ms, 95)), 1)},
        "builds": builds,
        "rows": [asdict(r) for r in rows],
        "prototype_top10_exact": sample,
    }


def report_md(res: dict) -> str:
    L = res["layer"]
    ks = res["queries"]["ks"]
    c = res["queries"]["counts"]
    groups = [g for g in GROUPS if c.get(g)]
    lines = [
        f"# ANN benchmark: l{L['level_m']}, {L['tiles']} tiles, {L['valid_cells']:,} valid cells",
        "",
        f"Machine: {res['machine']['platform']}. Queries: "
        + ", ".join(f"{c[g]} {g}" for g in groups)
        + ". Recall is per group; each k is its own search.",
        "",
        f"Exact search: p50 {res['exact_ms']['p50']} ms, p95 {res['exact_ms']['p95']} ms per query.",
        "",
        "| factory | build s | index MB |",
        "|---|---|---|",
        *[f"| `{f}` | {b['seconds']} | {b['bytes'] / 2**20:.0f} |" for f, b in res["builds"].items()],
        "",
    ]
    rec_cols = [f"{g} r@{k}" for k in ks for g in groups]
    lat_cols = [f"p50/p95 ms k={k}" for k in ks] + ["first query ms"]
    lines += [
        "| factory | nprobe | rerank | " + " | ".join(rec_cols + lat_cols) + " |",
        "|---|---|---|" + "---|" * (len(rec_cols) + len(lat_cols)),
    ]
    for r in res["rows"]:
        rec = [f"{r['recall'][g][k]:.3f}" for k in ks for g in groups]
        lat = [f"{r['p50_ms'][k]} / {r['p95_ms'][k]}" for k in ks] + [str(r["cold_ms"])]
        lines.append(f"| `{r['factory']}` | {r['nprobe']} | {r['rerank']} | " + " | ".join(rec + lat) + " |")
    if res["prototype_top10_exact"]:
        lines += [
            "",
            "Top 10 cells for the all-seed prototype (exact):",
            "",
            "| rank | score | lat, lon | map | chip |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {h['rank']} | {h['score']} | {h['lat']}, {h['lon']} | [maps]({h['maps']}) | [chip]({h['chip']}) |"
            for h in res["prototype_top10_exact"]
        ]
    lines += ["", "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind."]
    return "\n".join(lines) + "\n"
