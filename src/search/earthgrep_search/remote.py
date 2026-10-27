"""Layers that live only in S3 (older 40 m years on AWS), read on demand into a sparse local mirror.

The search box keeps the current year at 40 m and every year at 320 m on its NVMe (infra/aws/boot/search.sh). Any
other layer under <store>/index/<layer>/<build_id>/ is opened like this:

  materialize  download manifest.json, centroids.f32 and every region's .offsets (1 MiB each at k = 65,536), and
               create each {REGION}.bin as a sparse file of its full size. load_build() then reads it like a local
               build, and the scan processes memory-map it as usual.
  fetch        before a scan, download the cluster blocks the plan will read and are not on disk yet (ranged GETs,
               neighbouring blocks merged into one request), written in place with pwrite. A bitmap per region
               ({REGION}.have) records which clusters are on disk, so a repeated query reads nothing from S3.

Nothing here deletes: the mirror grows with use (the NVMe has ~5 TB to spare after the local layers).
"""

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol

import numpy as np

from earthgrep_search.index import ROW_BYTES, Build, Plan

LAYER_RE = re.compile(r"^l\d+-\d{4}$")  # l40-2025, l320-2017


class Store(Protocol):
    def list_dirs(self, prefix: str) -> list[str]: ...
    def exists(self, key: str) -> bool: ...
    def get(self, key: str) -> bytes: ...
    def get_range(self, key: str, start: int, end: int) -> bytes: ...  # bytes [start, end)


class LocalStore:
    """A store on the local file system (tests, laptop)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def list_dirs(self, prefix: str) -> list[str]:
        base = self.root / prefix
        return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []

    def exists(self, key: str) -> bool:
        return (self.root / key).is_file()

    def get(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def get_range(self, key: str, start: int, end: int) -> bytes:
        with open(self.root / key, "rb") as f:
            f.seek(start)
            return f.read(end - start)


class S3Store:
    """s3://bucket[/prefix] through boto3 (credentials from the instance profile on AWS)."""

    def __init__(self, url: str, connections: int = 128) -> None:
        import boto3
        from botocore.config import Config

        bucket, _, prefix = url.removeprefix("s3://").partition("/")
        self.bucket, self.prefix = bucket, prefix.strip("/") + "/" if prefix.strip("/") else ""
        cfg = Config(max_pool_connections=connections, retries={"max_attempts": 5, "mode": "adaptive"})
        self.s3 = boto3.client("s3", config=cfg)

    def _key(self, key: str) -> str:
        return self.prefix + key

    def list_dirs(self, prefix: str) -> list[str]:
        out: list[str] = []
        pages = self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=self._key(prefix.rstrip("/") + "/"), Delimiter="/"
        )
        for page in pages:
            out += [p["Prefix"].rstrip("/").rsplit("/", 1)[-1] for p in page.get("CommonPrefixes", [])]
        return sorted(out)

    def exists(self, key: str) -> bool:
        resp = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=self._key(key), MaxKeys=1)
        return any(o["Key"] == self._key(key) for o in resp.get("Contents", []))

    def get(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=self._key(key))["Body"].read()

    def get_range(self, key: str, start: int, end: int) -> bytes:
        resp = self.s3.get_object(Bucket=self.bucket, Key=self._key(key), Range=f"bytes={start}-{end - 1}")
        return resp["Body"].read()


def open_store(url: str | None) -> Store | None:
    """s3://… -> S3Store, a local path -> LocalStore; None or any other scheme (gs://) -> None."""
    if not url:
        return None
    if url.startswith("s3://"):
        return S3Store(url)
    if "://" in url:
        return None
    return LocalStore(Path(url))


def newest_builds(store: Store, prefix: str = "index") -> dict[str, str]:
    """{layer: newest build id that has a manifest.json} under <prefix>/ (build ids end in a UTC timestamp)."""
    out = {}
    for layer in store.list_dirs(prefix):
        if not LAYER_RE.match(layer):
            continue
        for build_id in reversed(store.list_dirs(f"{prefix}/{layer}")):
            if store.exists(f"{prefix}/{layer}/{build_id}/manifest.json"):
                out[layer] = build_id
                break
    return out


def _runs(starts: np.ndarray, ends: np.ndarray, max_gap: int) -> list[tuple[int, int, int, int]]:
    """Blocks (sorted by offset) -> requests (first block, last block + 1, start byte, end byte); blocks closer than
    max_gap bytes share one request (the gap is downloaded too, and is a whole number of other clusters' blocks)."""
    runs: list[tuple[int, int, int, int]] = []
    i0 = 0
    for i in range(1, len(starts) + 1):
        if i == len(starts) or starts[i] - ends[i - 1] > max_gap:
            runs.append((i0, i, int(starts[i0]), int(ends[i - 1])))
            i0 = i
    return runs


class TooMuchData(ValueError):
    """A query would download more than the per-request cap from S3."""


class Mirror:
    """A sparse local copy of one S3 build (see the module docstring)."""

    def __init__(
        self, store: Store, root: Path, layer: str, build_id: str, threads: int = 64, max_gap: int = 256 << 10
    ) -> None:
        self.store, self.layer, self.build_id = store, layer, build_id
        self.key = f"index/{layer}/{build_id}"
        self.path = Path(root) / layer / build_id
        self.threads, self.max_gap = threads, max_gap
        self.lock = threading.Lock()
        self._have: dict[int, np.ndarray] = {}

    def materialize(self) -> Path:
        """Download the small files and create the sparse .bin files (once; marker .complete)."""
        if (self.path / ".complete").is_file():
            return self.path
        self.path.mkdir(parents=True, exist_ok=True)
        manifest = self.store.get(f"{self.key}/manifest.json")
        regions = json.loads(manifest)["regions"]
        names = ["centroids.f32"] + [f"{r}.offsets" for r in regions]

        def pull(name: str) -> None:
            (self.path / name).write_bytes(self.store.get(f"{self.key}/{name}"))

        with ThreadPoolExecutor(self.threads) as pool:
            list(pool.map(pull, names))
        for r in regions:
            off = np.fromfile(self.path / f"{r}.offsets", dtype="<u8").reshape(-1, 2).astype(np.int64)
            size = int(off[-1, 0] + off[-1, 1] * ROW_BYTES) if len(off) else 0
            with open(self.path / f"{r}.bin", "ab") as f:
                f.truncate(size)
        (self.path / "manifest.json").write_bytes(manifest)  # last: load_build only sees a finished mirror
        (self.path / ".complete").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        return self.path

    def _bitmap(self, build: Build, r: int) -> np.ndarray:
        if r not in self._have:
            f = self.path / f"{build.regions[r]}.have"
            self._have[r] = np.fromfile(f, dtype=np.bool_) if f.is_file() else np.zeros(build.k, np.bool_)
        return self._have[r]

    def fetch(self, build: Build, p: Plan, max_bytes: int | None = None) -> dict:
        """Download the plan's cluster blocks that are not on disk yet. Returns {requests, bytes, ms}. Raises
        TooMuchData (and downloads nothing) if that is more than max_bytes."""
        t0 = time.perf_counter()
        jobs: list[tuple[int, int, int, np.ndarray]] = []  # (region, start, end, clusters covered)
        with self.lock:
            for r in p.regions:
                have = self._bitmap(build, r)
                cl = np.sort(p.clusters)
                cl = cl[(build.counts[r, cl] > 0) & ~have[cl]]
                if not len(cl):
                    continue
                # Blocks lie in cluster order within each .bin (load_build checks that the offsets tile the file in
                # that order), so the clusters between two merged blocks are exactly the bytes between them.
                starts = build.offsets[r, cl]
                ends = starts + build.counts[r, cl] * ROW_BYTES
                for i0, i1, a, b in _runs(starts, ends, self.max_gap):
                    lo, hi = int(cl[i0]), int(cl[i1 - 1]) + 1  # every cluster in [lo, hi) lies inside [a, b)
                    jobs.append((r, a, b, np.arange(lo, hi)))
            need = sum(b - a for _, a, b, _ in jobs)
            if max_bytes is not None and need > max_bytes:
                raise TooMuchData(f"{need / 1e9:.1f} GB to read from S3 for {self.layer}, cap {max_bytes / 1e9:.1f} GB")
            if jobs:
                self._download(build, jobs)
                for r in {j[0] for j in jobs}:
                    self._bitmap(build, r).tofile(self.path / f"{build.regions[r]}.have")
        stats = {
            "requests": len(jobs),
            "bytes": sum(b - a for _, a, b, _ in jobs),
            "ms": round((time.perf_counter() - t0) * 1e3, 1),
        }
        return stats

    def _download(self, build: Build, jobs: list[tuple[int, int, int, np.ndarray]]) -> None:
        fds = {r: os.open(self.path / f"{build.regions[r]}.bin", os.O_WRONLY) for r in {j[0] for j in jobs}}
        try:

            def one(job: tuple[int, int, int, np.ndarray]) -> None:
                r, a, b, clusters = job
                data = self.store.get_range(f"{self.key}/{build.regions[r]}.bin", a, b)
                if len(data) != b - a:
                    raise OSError(f"{build.regions[r]}.bin: got {len(data)} of {b - a} bytes at {a}")
                os.pwrite(fds[r], data, a)
                self._bitmap(build, r)[clusters] = True  # only after the bytes are written

            with ThreadPoolExecutor(self.threads) as pool:
                list(pool.map(one, jobs))
        finally:
            for fd in fds.values():
                os.close(fd)
