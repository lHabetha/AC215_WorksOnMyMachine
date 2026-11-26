"""Clustered, region-sharded index over one AEF year and level (docs/ms2/index-build.md).

    python -m earthgrep_index.clusters build  --build-id ID [--year 2024 --level 40 --k 16384 --regions all ...]
    python -m earthgrep_index.clusters kmeans --build-id ID [...]   # select + extract + k-means only
    python -m earthgrep_index.clusters verify --build-id ID [--recall-regions US-MA US-CO US-TX ...]
    python -m earthgrep_index.clusters sample                       # Rhode Island, k = 256, into data/sample

Steps (each resumable; re-running the same command skips finished work):
  select   AEF tiles of the year touching the selected state polygons (all: 48 states + DC)
  extract  pass 1a per tile: read level, drop masked + out-of-band cells, label states, Bernoulli sample
  kmeans   spherical k-means on `--sample-size` cells drawn uniformly from all kept cells -> centroids.f32
  assign   pass 1b per tile: nearest centroid of every cell
  shard    pass 2 per region: gather, sort by cluster, write {REGION}.bin / .offsets
  manifest index/l{level}-{year}/{build_id}/manifest.json with counts, sizes, timings and sha256 of every file
Storage root: --store or EARTHGREP_STORE (local path or gs://); local scratch: --scratch (fast disk, ~420 GB for
CONUS l40). Year, level and source are arguments and are recorded in the build id and manifest.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from earthgrep.aef import INDEX_SOURCES
from earthgrep.config import Settings
from earthgrep.runlog import get_logger, run
from earthgrep_index.clusters import kmeans as km
from earthgrep_index.clusters.regionmap import (
    CENSUS_STATES_5M_URL,
    DROP_NONE_ENV,
    REGIONS_FILE_ENV,
    load_regions,
    region_codes,
)
from earthgrep_index.clusters.shard import Shard, file_sha256, shard_all
from earthgrep_index.clusters.store import Store
from earthgrep_index.clusters.tiles import BuildPaths, TileJob, assign_all, extract_all, gather_sample, load_records

log = get_logger("index.clusters")

SAMPLE_REGIONS = ["US-RI"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_index.clusters", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    cmds = {
        "build": sub.add_parser("build", help="all steps up to the manifest"),
        "kmeans": sub.add_parser("kmeans", help="select, extract and k-means only"),
        "verify": sub.add_parser("verify", help="structure, source and recall checks of a finished build"),
        "recall": sub.add_parser("recall", help="recall@50 of scan rules only (fractions, cell floors, exact)"),
        "sample": sub.add_parser("sample", help="Rhode Island, k = 256, public data only, into data/sample"),
    }
    for name, q in cmds.items():
        sample = name == "sample"
        q.add_argument("--build-id", default=None, help="default: derived from year, level, k and the time")
        q.add_argument("--store", default=s.store or str(s.data_dir if not sample else s.data_dir / "sample"))
        q.add_argument("--scratch", type=Path, default=s.data_dir / ("sample/work" if sample else "work"))
        q.add_argument("--cache-dir", type=Path, default=s.cache_dir)
        q.add_argument("--year", type=int, default=s.years[0])
        q.add_argument("--level", type=int, default=40, help="cell size in metres (an AEF overview level)")
        q.add_argument("--source", choices=sorted(INDEX_SOURCES), default="sourcecoop" if sample else "gcs")
        q.add_argument("--regions", nargs="+", default=SAMPLE_REGIONS if sample else ["all"])
        q.add_argument(
            "--regions-file",
            default=None,
            help="GeoParquet (region, geometry) of the regions to shard by; default: the CONUS states",
        )
        q.add_argument("--k", type=int, default=256 if sample else 16_384)
        q.add_argument(
            "--centroids",
            type=Path,
            default=None,
            help="float32 [k, 64] file of an existing build: skip k-means and assign to these (add regions to a year)",
        )
        q.add_argument("--sample-size", type=int, default=20_000_000)
        q.add_argument("--sample-frac", type=float, default=0.25 if sample else 0.005, help="pass-1 Bernoulli rate")
        q.add_argument("--seed", type=int, default=0)
        q.add_argument("--max-iter", type=int, default=25)
        q.add_argument(
            "--hnsw-from", type=int, default=32_768, help="k at which training and assignment go through HNSW"
        )
        q.add_argument("--train-ef", type=int, default=32, help="HNSW efSearch in k-means training (Experiment 3)")
        q.add_argument("--workers", type=int, default=min(48, os.cpu_count() or 4), help="tile reader processes")
        q.add_argument("--threads", type=int, default=os.cpu_count() or 4, help="FAISS / numpy threads")
        q.add_argument("--shard-workers", type=int, default=4)
        q.add_argument("--mem-budget-gb", type=float, default=300)
        q.add_argument("--recall-regions", nargs="+", default=SAMPLE_REGIONS if sample else ["US-MA", "US-CO", "US-TX"])
        q.add_argument("--queries", type=int, default=20)
        q.add_argument("--conus-queries", type=int, default=0 if sample else 5)
        q.add_argument("--source-cells", type=int, default=10)
        q.add_argument("--fracs", type=float, nargs="+", default=[0.001, 0.002, 0.004])
        q.add_argument("--min-cells", type=int, nargs="*", default=[], help="cell floors to test (recall)")
    return p.parse_args(argv)


def default_build_id(a: argparse.Namespace) -> str:
    return f"aef-v1-{a.year}-l{a.level}-k{a.k}-{datetime.now(UTC):%Y%m%dT%H%MZ}"


def git_sha() -> str:
    if sha := os.environ.get("EARTHGREP_GIT_SHA"):
        return sha
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return "unknown"


class Build:
    def __init__(self, a: argparse.Namespace) -> None:
        self.a = a
        self.store = Store(a.store)
        self.paths = BuildPaths(a.store, a.build_id, str(a.scratch))
        self.tmp = f"tmp-build/{a.build_id}"
        self.out = f"index/l{a.level}-{a.year}/{a.build_id}"
        if a.regions_file:  # the extract worker processes load the same regions (tiles._states)
            os.environ[REGIONS_FILE_ENV] = str(a.regions_file)
        self.states, self.none = load_regions(a.cache_dir, a.regions_file)
        self.codes = region_codes(self.states, self.none)
        none = self.none
        # "served": every region but the none region, which is then labelled and clustered but never written
        # (outside the chosen countries it can hold billions of cells of neighbouring land and sea).
        if a.regions == ["served"]:
            os.environ[DROP_NONE_ENV] = "1"
        if a.regions in (["all"], ["served"]):
            self.wanted = [r for r in self.codes if r != none] + ([none] if a.regions == ["all"] else [])
        else:
            self.wanted = list(a.regions)
        unknown = set(self.wanted) - set(self.codes)
        if unknown:
            raise SystemExit(f"unknown regions: {sorted(unknown)}")

    def step(self, name: str, fn: Callable[[], dict | None]) -> dict:
        """Run fn unless the step has a finished record; store and return the record (with seconds)."""
        rel = f"{self.tmp}/steps/{name}.json"
        if self.store.exists(rel):
            rec = self.store.read_json(rel)
            log.info("step already done", extra={"step": name})
            return rec
        log.info("step start", extra={"step": name})
        t0 = time.time()
        rec = fn() or {}
        rec["seconds"] = round(time.time() - t0, 1)
        rec["finished_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
        self.store.write_json(rel, rec)
        log.info("step done", extra={"step": name, "seconds": rec["seconds"]})
        return rec

    def params(self) -> dict:
        a = self.a
        return {
            "build_id": a.build_id,
            "year": a.year,
            "level_m": a.level,
            "k": a.k,
            "seed": a.seed,
            "sample_size": a.sample_size,
            "sample_frac": a.sample_frac,
            "regions": a.regions,
            "source": a.source,
            "source_index": INDEX_SOURCES[a.source][0],
            "states": CENSUS_STATES_5M_URL if not a.regions_file else None,
            "regions_file": str(a.regions_file) if a.regions_file else None,
            "store": a.store,
            "git_sha": git_sha(),
        }

    def select(self) -> dict:
        from shapely.ops import unary_union

        from earthgrep.regions import REGIONS, conus_land, tiles_in, tiles_in_shape

        everything = self.a.regions in (["all"], ["served"])
        sel = self.states if everything else self.states[self.states.region.isin(self.wanted)]
        shape = unary_union(list(sel.geometry))
        tiles = tiles_in_shape(self.a.cache_dir, self.a.year, shape, self.a.source)
        rec: dict = {
            "params": self.params(),
            "tiles": [{"tile_id": t.tile_id, "zone": t.zone, "url": t.url} for t in tiles],
        }
        if self.a.regions == ["all"] and not self.a.regions_file:  # relation to D15's two CONUS counts
            land = {t.tile_id for t in tiles_in_shape(self.a.cache_dir, self.a.year, conus_land(self.a.cache_dir))}
            bbox = {t.tile_id for t in tiles_in(self.a.cache_dir, self.a.year, REGIONS["conus"])}
            ours = {t.tile_id for t in tiles}
            rec["selection_vs_d15"] = {
                "states_5m": len(ours),
                "conus_land_ne110m": len(land),
                "conus_bbox": len(bbox),
                "states_and_land": len(ours & land),
                "states_only": sorted(ours - land),
                "land_only": sorted(land - ours),
                "states_not_in_bbox": sorted(ours - bbox),
            }
        return rec

    def jobs(self) -> list[TileJob]:
        rec = self.step("select", self.select)
        return [TileJob(**t) for t in rec["tiles"]]

    def extract(self) -> list[dict]:
        jobs = self.jobs()

        def go() -> dict:
            recs = extract_all(
                jobs, self.a.level, self.paths, str(self.a.cache_dir), self.a.sample_frac, self.a.seed, self.a.workers
            )
            return summarise(recs, self.codes)

        self.step("extract", go)
        return load_records(self.paths, [j.tile_id for j in jobs])

    def kmeans(self, records: list[dict]) -> np.ndarray:
        a = self.a
        cpath = Path(a.scratch) / a.build_id / "centroids.f32"

        def given() -> dict:
            cents = np.fromfile(a.centroids, dtype="<f4")
            if cents.size != a.k * 64:
                raise SystemExit(f"{a.centroids}: {cents.size} floats, expected k x 64 = {a.k * 64}")
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cents.tofile(cpath)
            sha = file_sha256(cpath)
            self.store.put(cpath, f"{self.tmp}/centroids.f32")
            return {
                "centroids_id": f"given-{sha[:12]}",
                "centroids_sha256": sha,
                "centroids_from": str(a.centroids),
                "k": a.k,
                "history": [],
            }

        def go() -> dict:
            if a.centroids is not None:
                return given()
            os.environ.setdefault("OMP_NUM_THREADS", str(a.threads))
            import faiss

            faiss.omp_set_num_threads(a.threads)
            t0 = time.time()
            x8 = gather_sample(self.paths, [r["tile_id"] for r in records], a.sample_size, a.seed)
            x = km.unit_rows(x8)
            t_sample = time.time() - t0
            log.info("kmeans sample", extra={"n": len(x), "k": a.k, "s": round(t_sample, 1)})
            train_ef = a.train_ef if a.k >= a.hnsw_from else None
            cents, hist = km.train(
                x, a.k, a.seed, max_iter=a.max_iter, on_iter=lambda r: log.info("kmeans", extra=r), train_ef=train_ef
            )
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cents.astype("<f4").tofile(cpath)
            sha = file_sha256(cpath)
            self.store.put(cpath, f"{self.tmp}/centroids.f32")
            return {
                "centroids_id": f"km-{a.build_id}-s{a.seed}-{sha[:12]}",
                "centroids_sha256": sha,
                "k": a.k,
                "seed": a.seed,
                "sample_cells": len(x),
                "sample_pool_frac": a.sample_frac,
                "sample_s": round(t_sample, 1),
                "init": "k distinct sample points drawn with the seed",
                "assignment": "exact inner product (FAISS IndexFlatIP)"
                if train_ef is None
                else f"HNSW over the centroids, M {km.HNSW_M}, efSearch {train_ef}; final objective exact",
                "history": hist,
            }

        rec = self.step("kmeans", go)
        if not cpath.exists():
            self.store.get(f"{self.tmp}/centroids.f32", cpath)
        if file_sha256(cpath) != rec["centroids_sha256"]:
            raise SystemExit("centroids.f32 does not match the kmeans record")
        return np.fromfile(cpath, dtype="<f4").reshape(a.k, -1)

    def assign(self, records: list[dict], cents: np.ndarray) -> None:
        ids = [r["tile_id"] for r in records]

        def go() -> dict:
            a = self.a
            if a.k < a.hnsw_from:
                return {"method": "exact"} | assign_all(self.paths, ids, cents, a.threads, None)
            check = km.unit_rows(gather_sample(self.paths, ids, 1_000_000, a.seed + 1))
            ef, table = km.choose_ef(cents, check)
            log.info("assign ef", extra={"ef": ef, "table": table})
            return {"method": "hnsw", "ef": ef, "ef_table": table} | assign_all(self.paths, ids, cents, a.threads, ef)

        self.step("assign", go)

    def shard(self, records: list[dict]) -> dict:
        from earthgrep_index.clusters.tiles import fetch_chunks

        def go() -> dict:
            fetch_chunks(self.paths, [r["tile_id"] for r in records], ("vec", "ids", "clu"))
            entries = shard_all(
                self.codes,
                self.wanted,
                self.paths,
                records,
                self.a.k,
                self.out,
                self.a.shard_workers,
                self.a.mem_budget_gb,
            )
            return {"regions": entries}

        return self.step("shard", go)

    def manifest(self) -> dict:
        a = self.a
        steps = {n: self.store.read_json(f"{self.tmp}/steps/{n}.json") for n in ("select", "extract", "kmeans")}
        steps |= {n: self.store.read_json(f"{self.tmp}/steps/{n}.json") for n in ("assign", "shard")}
        cpath = Path(a.scratch) / a.build_id / "centroids.f32"
        self.store.put(cpath, f"{self.out}/centroids.f32")
        regions = steps["shard"]["regions"]
        ex = steps["extract"]
        files = {"centroids.f32": steps["kmeans"]["centroids_sha256"]}
        for r, e in regions.items():
            files[f"{r}.bin"] = e["sha256_bin"]
            files[f"{r}.offsets"] = e["sha256_offsets"]
        m = {
            "format_version": 1,
            **steps["select"]["params"],
            "source_bucket": "gs://alphaearth_foundations/satellite_embedding/v1/annual"
            if a.source == "gcs"
            else "https://data.source.coop/tge-labs/aef/v1/annual",
            "centroids_id": steps["kmeans"]["centroids_id"],
            "region_codes": self.codes,
            "served_regions": [r for r in self.wanted if r != self.none],
            "tile_count": len(steps["select"]["tiles"]),
            "selection_vs_d15": steps["select"].get("selection_vs_d15"),
            "dedupe": {k2: ex[k2] for k2 in ("valid", "out_of_band", "kept", "masked")},
            "cells_total": int(sum(e["cells"] for e in regions.values())),
            "bytes_total": int(sum(e["bin_bytes"] + e["offsets_bytes"] for e in regions.values())),
            "regions": {
                r: {k2: e[k2] for k2 in ("code", "cells", "bin_bytes", "offsets_bytes", "nonempty_clusters")}
                for r, e in regions.items()
            },
            "kmeans": {k2: v for k2, v in steps["kmeans"].items() if k2 != "history"}
            | {"objective": steps["kmeans"]["history"]},
            "assignment": {k2: v for k2, v in steps["assign"].items() if k2 != "finished_utc"},
            "timings_s": {n: s.get("seconds") for n, s in steps.items()},
            "sha256": files,
            "format": {
                "bin": "per cluster c = 0..k-1: int8 vectors [n_c, 64] then uint64 cell ids [n_c] (little-endian)",
                "offsets": "uint64 [k, 2] little-endian: (byte offset of cluster c in .bin, n_c)",
                "centroids": "float32 [k, 64] little-endian, unit rows",
                "cell_id": "docs/decisions.md D6 (earthgrep.grid.unpack)",
                "vectors": "AEF int8 quantisation unchanged; de-quantise with (v/127.5)**2 * sign(v)",
                "attribution": "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and "
                "Google DeepMind. (CC-BY 4.0)",
            },
            "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self.store.write_json(f"{self.out}/manifest.json", m)
        log.info("manifest", extra={"uri": self.store.uri(f"{self.out}/manifest.json"), "cells": m["cells_total"]})
        return m

    def build(self) -> dict:
        records = self.extract()
        cents = self.kmeans(records)
        self.assign(records, cents)
        self.shard(records)
        return self.manifest()


def summarise(recs: list[dict], codes: list[str]) -> dict:
    per_region = np.zeros(len(codes), np.int64)
    for r in recs:
        for g, (s, e) in r["region_ranges"].items():
            per_region[int(g)] += e - s
    return {
        "tiles": len(recs),
        "cells": int(sum(r["cells"] for r in recs)),
        "valid": int(sum(r["valid"] for r in recs)),
        "masked": int(sum(r["cells"] - r["valid"] for r in recs)),
        "out_of_band": int(sum(r["out_of_band"] for r in recs)),
        "kept": int(sum(r["kept"] for r in recs)),
        "sampled": int(sum(r["sampled"] for r in recs)),
        "tiles_with_out_of_band": int(sum(r["out_of_band"] > 0 for r in recs)),
        "read_s_median": float(np.median([r["read_s"] for r in recs])) if recs else None,
        "cells_per_region": {codes[i]: int(n) for i, n in enumerate(per_region) if n},
    }


def verify(a: argparse.Namespace) -> dict:
    from earthgrep_index.clusters import verify as vf

    b = Build(a)
    m = b.store.read_json(f"{b.out}/manifest.json")
    local = Path(a.scratch) / a.build_id / "out"
    out: dict = {"build_id": a.build_id, "structure": {}, "sha256_mismatch": []}
    shards: dict[str, Shard] = {}
    for r in m["regions"]:
        for ext in ("bin", "offsets"):
            p = local / f"{r}.{ext}"
            if not p.exists():
                b.store.get(f"{b.out}/{r}.{ext}", p)
        shards[r] = Shard(local / f"{r}.bin", local / f"{r}.offsets")
        out["structure"][r] = vf.check_shard(shards[r], m["k"])
        if shards[r].n != m["regions"][r]["cells"]:
            raise SystemExit(f"{r}: {shards[r].n} cells, manifest says {m['regions'][r]['cells']}")
    cpath = local / "centroids.f32"
    if not cpath.exists():
        b.store.get(f"{b.out}/centroids.f32", cpath)
    with_sha = [*(f"{r}.{e}" for r in m["regions"] for e in ("bin", "offsets")), "centroids.f32"]

    def sha_ok(name: str) -> tuple[str, bool]:
        return name, file_sha256(local / name) == m["sha256"][name]

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(16) as pool:
        out["sha256_mismatch"] = [n for n, ok in pool.map(sha_ok, with_sha) if not ok]
    cents = vf.load_centroids(cpath, m["k"])
    rng = np.random.default_rng(a.seed + 99)
    records = load_records(b.paths, [t["tile_id"] for t in b.store.read_json(f"{b.tmp}/steps/select.json")["tiles"]])
    served = [r for r in m["served_regions"] if shards[r].n]
    src_rows = []
    for r in rng.choice(served, size=a.source_cells):
        src_rows += vf.random_rows(shards[str(r)], 1, rng)
    out["source_check"] = vf.check_against_source(src_rows, records, m["level_m"])
    region_rows = []
    for r in [*served, b.none]:
        if r in shards and shards[r].n:
            region_rows += [(r, cid) for _, cid in vf.random_rows(shards[r], min(200, shards[r].n), rng)]
    out["region_check"] = vf.check_regions(region_rows, b.states)
    log.info("region check", extra=out["region_check"])
    fracs = tuple(a.fracs)
    out["recall"] = []
    for r in a.recall_regions:
        if r in shards and shards[r].n:
            res = vf.recall_table(r, [shards[r]], cents, a.queries, fracs, a.seed + 7)
            out["recall"].append(res)
            log.info("recall", extra=res)
    if a.conus_queries:
        res = vf.recall_table("CONUS", [shards[r] for r in served], cents, a.conus_queries, fracs, a.seed + 8)
        out["recall"].append(res)
        log.info("recall", extra=res)
    b.store.write_json(f"{b.tmp}/verify.json", out)
    return out


def recall(a: argparse.Namespace) -> dict:
    """Scan-rule comparison on a finished build's local shards (fetched from the store if missing)."""
    from earthgrep_index.clusters import verify as vf

    store = Store(a.store)
    out_rel = f"index/l{a.level}-{a.year}/{a.build_id}"
    m = store.read_json(f"{out_rel}/manifest.json")
    local = Path(a.scratch) / a.build_id / "out"
    names = [*(f"{r}.{e}" for r in a.recall_regions for e in ("bin", "offsets")), "centroids.f32"]
    for n in names:
        if not (local / n).exists():
            store.get(f"{out_rel}/{n}", local / n)
    cents = vf.load_centroids(local / "centroids.f32", m["k"])
    res = []
    for r in a.recall_regions:
        sh = Shard(local / f"{r}.bin", local / f"{r}.offsets")
        t = vf.recall_table(r, [sh], cents, a.queries, tuple(a.fracs), a.seed + 7, tuple(a.min_cells))
        log.info("recall", extra=t)
        res.append(t)
    out = {"build_id": a.build_id, "recall": res}
    store.write_json(f"tmp-build/{a.build_id}/recall-rules.json", out)
    return out


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    a.build_id = a.build_id or default_build_id(a)
    with run():
        log.info("start", extra={"cmd": a.cmd, "build_id": a.build_id, "store": a.store})
        if a.cmd == "verify":
            res: dict = verify(a)
        elif a.cmd == "recall":
            res = recall(a)
        else:
            b = Build(a)
            if a.cmd == "kmeans":
                b.kmeans(b.extract())
                res = {"build_id": a.build_id}
            else:
                res = b.build()
                if a.cmd == "sample":
                    res = verify(a)
        print(json.dumps(res, indent=1, default=str)[:20000])
        checks = res.get("source_check") or []
        ok = not res.get("sha256_mismatch") and all(isinstance(c, dict) and c.get("ok", True) for c in checks)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
