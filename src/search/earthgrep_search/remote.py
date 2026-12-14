"""Layers that live only in S3 (older 40 m years on AWS), read on demand into a sparse local mirror with a size cap.

The search box keeps the current year at 40 m and every year at 320 m on its NVMe (infra/aws/boot/search.sh), and
since 5 Nov 2026 the change store too, so only a few hundred GB are left for this mirror. Any other layer under
<store>/index/<layer>/<build_id>/ is opened like this:

  materialize  download manifest.json, centroids.f32 and every region's .offsets (1 MiB each at k = 65,536), and
               create each {REGION}.bin as a sparse file of its full size. load_build() then reads it like a local
               build, and the scan processes memory-map it as usual.
  fetch        before a scan, download the byte ranges the scan will read and that are not on disk yet, in pages of
               PAGE bytes (ranged GETs, neighbouring pages merged into one request up to max_gap, at most
               MAX_REQUEST bytes each), written in place with pwrite. Whole-region plans read whole cluster blocks;
               a polygon mask (scanv2.Scope with mask_dir) reads only its cells' 64-byte vectors and 8-byte ids, so a
               county in Texas does not download Texas. fetch_ids() reads only the id part of every cluster block
               (1/9 of a region), which is what a polygon mask on a remote layer is made from (scopes.ScopeStore).
               A bitmap per region ({REGION}.pages, bit-packed) records which pages are on disk.
  evict        every Mirror of the service shares one MirrorCache: a cap on the bytes all mirrors hold
               (EARTHGREP_MIRROR_MAX_GB) and a floor on the free space of their file system
               (EARTHGREP_MIRROR_MIN_FREE_GB). Before a download it frees room by punching holes into the least
               recently used chunks (CHUNK bytes; last use per chunk in {REGION}.used) and clearing their pages, so a
               later query fetches them again.

Safety with the scans: the scan processes memory-map the .bin files and must never read a hole punched under them
(it reads as zeros, not as an error). So every request that reads a remote layer holds a Lease from fetch to the end
of its scan: the chunks it fetched or found on disk are pinned (a count per chunk), and eviction only takes chunks
nobody pins. A chunk is pinned before its pages are downloaded and while they are written, so a download never races
an eviction of its own pages. If the cap cannot be met, the fetch raises CacheFull and downloads nothing: HTTP 503
with Retry-After when other running queries pin the rest (transient), without it when the disk's free-space floor is
reached by other files or the query's own data exceeds the cap (CacheFull.reason). Files are never truncated (a
truncated mapping is a SIGBUS).

Two fetches of one layer run at the same time; a page another fetch is downloading is waited for, not downloaded
twice. A mirror of an older build or in the old format (one .have bitmap of clusters, before Nov 2026) is deleted at
start-up; a region whose file holds more blocks than its bitmap accounts for (a crash between write and bitmap) gets
the unaccounted pages punched out.
"""

import ctypes
import ctypes.util
import json
import math
import os
import re
import shutil
import threading
import time
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import numpy as np

from earthgrep.aef import DIM
from earthgrep.runlog import get_logger
from earthgrep_search.index import NONE_REGION, ROW_BYTES, Build, Plan

if TYPE_CHECKING:
    from earthgrep_search.scanv2 import Scope

LAYER_RE = re.compile(r"^l\d+-\d{4}$")  # l40-2025, l320-2017
PAGE = 16 << 10  # bytes per fetched page: a county's rows in one cluster block are a few KB
CHUNK_PAGES = 64  # pages per eviction chunk (1 MiB): LRU times and pins are kept per chunk
CHUNK = PAGE * CHUNK_PAGES
MAX_REQUEST = 64 << 20  # bytes per ranged GET (a whole-region plan is one run of the file)
FORMAT = "2"  # .format of a mirror: 2 = page bitmaps (.pages, .used)

log = get_logger("search")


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


def split_prefixes(prefixes: str) -> list[str]:
    """EARTHGREP_INDEX_PREFIXES ("history/recluster/2025-v1/index index") -> ["history/...", "index"]."""
    return [p.strip("/") for p in prefixes.replace(",", " ").split() if p.strip("/")]


def newest_sources(store: Store, prefixes: list[str]) -> dict[str, tuple[str, str]]:
    """{layer: (prefix, newest build id)}: each layer from the first prefix that has a finished build of it."""
    out: dict[str, tuple[str, str]] = {}
    for p in prefixes:
        for layer, build_id in newest_builds(store, p).items():
            out.setdefault(layer, (p, build_id))
    return out


def _centroids_tag(store: Store, key: str, manifest: dict) -> str | bytes:
    """What says two builds share their centroids: the manifest's sha256 of centroids.f32, else the file itself."""
    sha = (manifest.get("sha256") or {}).get("centroids.f32")
    return str(sha) if sha else store.get(f"{key}/centroids.f32")


def layer_sources(store: Store, prefixes: list[str]) -> dict[str, list[str]]:
    """{layer: [build key, ...]}: the newest finished build of each layer under every prefix, in prefix order, as
    "<prefix>/<layer>/<build_id>". One layer can come from several builds (the recluster of 26 Nov 2026: supplement
    builds add the new countries' older years, history/recluster/supp/index/). The first build is the layer's own
    (its build id, its centroids); a later one adds the regions the earlier ones lack, and only if it has the same
    centroids (else its clusters mean something else: e.g. the old 2025 index behind the reclustered one)."""
    found: dict[str, list[str]] = {}
    for p in prefixes:
        for layer, build_id in newest_builds(store, p).items():
            found.setdefault(layer, []).append(f"{p}/{layer}/{build_id}")
    tags: dict[str, str | bytes] = {}

    def tag(key: str) -> str | bytes:
        if key not in tags:
            tags[key] = _centroids_tag(store, key, json.loads(store.get(f"{key}/manifest.json")))
        return tags[key]

    out: dict[str, list[str]] = {}
    for layer, keys in found.items():
        out[layer] = [keys[0]]
        for key in keys[1:]:
            try:
                same = tag(key) == tag(keys[0])
            except Exception as e:  # a broken extra build (missing file, bad JSON) must not take the layer down
                log.error("layer source unreadable", extra={"key": key, "error": repr(e)})
                continue
            if same:
                out[layer].append(key)
            else:
                log.info("layer source skipped: other centroids", extra={"layer": layer, "key": key})
    return out


def build_prefix(store: Store, prefixes: list[str], layer: str, build_id: str) -> str | None:
    """The first prefix holding <prefix>/<layer>/<build_id>/manifest.json (where a local build came from)."""
    return next((p for p in prefixes if store.exists(f"{p}/{layer}/{build_id}/manifest.json")), None)


def _runs(starts: np.ndarray, ends: np.ndarray, max_gap: int) -> list[tuple[int, int, int, int]]:
    """Ranges (sorted by offset) -> requests (first range, last range + 1, start byte, end byte); ranges closer than
    max_gap bytes share one request (the gap is downloaded too)."""
    if not len(starts):
        return []
    cut = np.flatnonzero(np.asarray(starts[1:]) - np.asarray(ends[:-1]) > max_gap) + 1
    first = np.concatenate([[0], cut])
    last = np.concatenate([cut, [len(starts)]])
    return [(int(a), int(b), int(starts[a]), int(ends[b - 1])) for a, b in zip(first, last, strict=True)]


def span_pages(starts: np.ndarray, ends: np.ndarray) -> np.ndarray:
    """Sorted page numbers (int64) that hold any byte of the ranges [starts, ends) (empty ranges hold none)."""
    starts, ends = np.asarray(starts, np.int64), np.asarray(ends, np.int64)
    keep = ends > starts
    starts, ends = starts[keep], ends[keep]
    if not len(starts):
        return np.empty(0, np.int64)
    p0, p1 = starts // PAGE, (ends - 1) // PAGE + 1
    n = p1 - p0
    if int(n.max()) == 1:
        return np.unique(p0)
    idx = np.repeat(p0 - np.concatenate([[0], np.cumsum(n)[:-1]]), n) + np.arange(int(n.sum()))
    return np.unique(idx)


def plan_pages(build: Build, p: Plan, scope: Scope | None = None) -> dict[int, np.ndarray]:
    """{region: pages} a scan of the plan reads: whole cluster blocks, or with a polygon mask only the masked cells'
    vectors and ids in the plan's clusters (what scanv2.scan_scope and sample.read_sample touch)."""
    from earthgrep_search.scanv2 import mask_rows

    cl = np.sort(np.asarray(p.clusters, np.int64))
    in_plan = np.zeros(build.k, bool)
    in_plan[cl] = True
    out = {}
    for r in p.regions:
        if scope is None or scope.mask_dir is None:
            c = cl[build.counts[r, cl] > 0]
            s = build.offsets[r, c]
            e = s + build.counts[r, c] * ROW_BYTES
        else:
            rows = np.asarray(mask_rows(scope.mask_dir, build.regions[r]), np.int64)
            row0 = build.offsets[r] // ROW_BYTES
            c = np.searchsorted(row0, rows, side="right") - 1
            keep = in_plan[c]
            rows, c = rows[keep], c[keep]
            j = rows - row0[c]
            off, n = build.offsets[r, c], build.counts[r, c]
            vec, ids = off + j * DIM, off + n * DIM + j * 8
            s, e = np.concatenate([vec, ids]), np.concatenate([vec + DIM, ids + 8])
        pages = span_pages(s, e)
        if len(pages):
            out[r] = pages
    return out


def id_pages(build: Build, regions: list[int]) -> dict[int, np.ndarray]:
    """{region: pages} holding the cell ids of every cluster block (the last 8 bytes per cell of each block)."""
    out = {}
    for r in regions:
        off, n = build.offsets[r], build.counts[r]
        pages = span_pages(off + n * DIM, off + n * ROW_BYTES)
        if len(pages):
            out[r] = pages
    return out


class TooMuchData(ValueError):
    """A query would download more than the per-request cap from S3."""


class CacheFull(RuntimeError):
    """The mirror cache cannot make room. `reason`: "pinned" (running queries hold what could be evicted, or other
    downloads have reserved it: transient, retry after `retry_after` seconds), "floor" (other files on the disk leave
    less than the free-space floor even with the cache empty), "cap" (the request alone needs more than the cap).
    Only "pinned" carries retry_after (the app's Retry-After header; the agent retries a 503 that has one)."""

    def __init__(self, msg: str, reason: str = "pinned", retry_after: int | None = None) -> None:
        super().__init__(msg)
        self.reason, self.retry_after = reason, retry_after


RETRY_AFTER_S = 60  # Retry-After of a CacheFull("pinned"): about one query's time (the agent caps it at 60)


_LIBC: list[ctypes.CDLL] = []
_PUNCH_WARNED: list[bool] = []


def punch_hole(fd: int, offset: int, length: int) -> bool:
    """Free the file's blocks in [offset, offset + length) without changing its size (Linux fallocate with
    FALLOC_FL_PUNCH_HOLE | FALLOC_FL_KEEP_SIZE; the range reads as zeros afterwards). False where unsupported (macOS:
    the pages are still forgotten and fetched again, but their disk space is not given back)."""
    try:
        if not _LIBC:
            libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
            libc.fallocate.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int64, ctypes.c_int64]
            _LIBC.append(libc)
        if _LIBC[0].fallocate(fd, 0x02 | 0x01, offset, length) == 0:
            return True
        err = os.strerror(ctypes.get_errno())
    except (AttributeError, OSError) as e:
        err = repr(e)
    if not _PUNCH_WARNED:
        _PUNCH_WARNED.append(True)
        log.warning("cannot punch holes: evicted pages keep their disk space", extra={"error": err})
    return False


def free_bytes(path: Path) -> int:
    """Bytes an unprivileged process may still write on path's file system."""
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def _write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{threading.get_ident()}")
    tmp.write_bytes(data)
    tmp.replace(path)


class Region:
    """What is on disk of one sparse {REGION}.bin: present pages, and per chunk the present pages, the last use and
    the pins of running requests. Changed only under MirrorCache.cond."""

    def __init__(self, path: Path) -> None:
        self.path = path  # the .bin
        self.size = path.stat().st_size
        self.pages = -(-self.size // PAGE)
        self.chunks = -(-self.pages // CHUNK_PAGES)
        self.have = np.zeros(self.pages, bool)
        f = self.side("pages")
        if f.is_file():
            bits = np.unpackbits(np.fromfile(f, np.uint8))
            if len(bits) >= self.pages:
                self.have = bits[: self.pages].astype(bool)
        self.used = np.zeros(self.chunks, np.float64)  # time.time() of the last request that pinned the chunk
        f = self.side("used")
        if f.is_file():
            u = np.fromfile(f, "<f8")
            if len(u) == self.chunks:
                self.used = u.astype(np.float64)
        self.cnt = np.bincount(np.flatnonzero(self.have) // CHUNK_PAGES, minlength=self.chunks).astype(np.int64)
        self.pins = np.zeros(self.chunks, np.int64)
        self.busy = np.zeros(self.pages, bool)  # pages a fetch is downloading now
        self.dirty = False

    def side(self, what: str) -> Path:
        return self.path.with_name(self.path.name.removesuffix(".bin") + f".{what}")

    @property
    def bytes(self) -> int:
        return int(self.cnt.sum()) * PAGE

    def reclaim(self) -> int:
        """Punch out the pages the bitmap does not list if the file holds more blocks than it accounts for (a crash
        between pwrite and the bitmap). Returns the bytes freed (estimated from st_blocks)."""
        extra = os.stat(self.path).st_blocks * 512 - self.bytes
        if extra <= CHUNK:
            return 0
        edge = np.diff(np.concatenate([[0], (~self.have).astype(np.int8), [0]]))
        fd = os.open(self.path, os.O_WRONLY)
        try:
            for p0, p1 in zip(np.flatnonzero(edge == 1).tolist(), np.flatnonzero(edge == -1).tolist(), strict=True):
                punch_hole(fd, p0 * PAGE, min(self.size, p1 * PAGE) - p0 * PAGE)
        finally:
            os.close(fd)
        return extra

    def mark(self, p0: int, p1: int) -> int:
        """Pages [p0, p1) are on disk now; returns the bytes newly accounted."""
        new = np.flatnonzero(~self.have[p0:p1]) + p0
        self.have[p0:p1] = True
        np.add.at(self.cnt, new // CHUNK_PAGES, 1)
        self.dirty = True
        return len(new) * PAGE

    def evict(self, chunks: np.ndarray) -> int:
        """Punch the chunks out of the file and forget their pages; returns the bytes freed."""
        chunks = np.unique(chunks)
        freed = int(self.cnt[chunks].sum()) * PAGE
        sel = np.zeros(self.chunks, bool)
        sel[chunks] = True
        self.have &= ~np.repeat(sel, CHUNK_PAGES)[: self.pages]
        self.cnt[chunks] = 0
        self.dirty = True
        fd = os.open(self.path, os.O_WRONLY)
        try:
            for _i0, _i1, a, b in _runs(chunks * CHUNK, np.minimum((chunks + 1) * CHUNK, self.size), 0):
                punch_hole(fd, a, b - a)
        finally:
            os.close(fd)
        return freed

    def save(self) -> None:
        if self.dirty:
            _write(self.side("pages"), np.packbits(self.have).tobytes())
            _write(self.side("used"), self.used.astype("<f8").tobytes())
            self.dirty = False


class Lease:
    """The chunks one request reads from remote layers, pinned until release(): hold it (a context manager) from the
    first fetch to the end of the scan. Also counts the request's S3 requests and bytes over all its fetches."""

    def __init__(self, cache: MirrorCache) -> None:
        self.cache = cache
        self.held: list[tuple[Region, np.ndarray]] = []
        self.requests = 0
        self.bytes = 0

    def pin(self, st: Region, chunks: np.ndarray) -> None:
        """Under cache.cond."""
        chunks = np.unique(chunks)
        st.pins[chunks] += 1
        st.used[chunks] = time.time()
        st.dirty = True
        self.held.append((st, chunks))

    def release(self) -> None:
        with self.cache.cond:
            for st, chunks in self.held:
                st.pins[chunks] -= 1
            self.held.clear()

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


class MirrorCache:
    """The bytes all mirrors of the service hold: at most max_bytes, and their file system keeps min_free bytes
    free. Least recently used chunks no lease pins are evicted to make room (module docstring)."""

    def __init__(
        self,
        max_bytes: float = math.inf,
        min_free: int = 0,
        free: Callable[[Path], int] = free_bytes,
        root: Path | None = None,
    ) -> None:
        self.max_bytes, self.min_free, self.free = max_bytes, min_free, free
        self.root = Path(root) if root is not None else None  # where the mirrors live (stats: free space there)
        self.cond = threading.Condition()
        self.mirrors: list[Mirror] = []
        self.used = 0  # bytes of the pages on disk, all mirrors
        self.reserved = 0  # bytes the downloads in flight will add
        self.evicted = 0  # bytes evicted since start

    def lease(self) -> Lease:
        return Lease(self)

    def register(self, mirror: Mirror) -> None:
        """Add a new mirror. Its state is loaded (bitmaps read, unaccounted pages punched out, an old format deleted:
        seconds per layer) before the lock is taken: nobody else sees the mirror yet, and /health's stats() and the
        other mirrors' fetches must not wait for that."""
        got = mirror.load_state()
        with self.cond:
            self.mirrors.append(mirror)
            self.used += got

    def make_room(self, need: int, path: Path, lease: Lease | None = None) -> int:
        """Under cond: evict least recently used unpinned chunks until `need` more bytes fit under the cap and above
        the free-space floor; returns the bytes evicted. Raises CacheFull (evicting nothing) if they are not enough
        (`lease`: the asking request's, so its own pins do not count as "running queries")."""
        if need <= 0:
            return 0
        free = self.free(path) - self.reserved
        cap_excess = self.used + self.reserved + need - self.max_bytes
        floor_excess = self.min_free + need - free
        excess = max(cap_excess, floor_excess)
        if excess <= 0:
            return 0
        owners: list[tuple[Region, np.ndarray]] = []
        for m in self.mirrors:
            for st in m.files.values():
                c = np.flatnonzero((st.cnt > 0) & (st.pins == 0))
                if len(c):
                    owners.append((st, c))
        evictable = sum(int(st.cnt[c].sum()) * PAGE for st, c in owners)
        if evictable < excess:
            raise self._full(need, free, excess, evictable, floor_excess > cap_excess, lease)
        who = np.concatenate([np.full(len(c), i) for i, (_, c) in enumerate(owners)])
        chunk = np.concatenate([c for _, c in owners])
        when = np.concatenate([st.used[c] for st, c in owners])
        size = np.concatenate([st.cnt[c] * PAGE for st, c in owners])
        order = np.argsort(when, kind="stable")
        take = order[: int(np.searchsorted(np.cumsum(size[order]), excess)) + 1]
        freed = 0
        for i in np.unique(who[take]).tolist():
            st = owners[i][0]
            freed += st.evict(chunk[take][who[take] == i])
            st.save()
        self.used -= freed
        self.evicted += freed
        log.info("mirror evicted", extra={"bytes": freed, "need": need, "used": self.used})
        return freed

    def _full(self, need: int, free: int, excess: float, evictable: int, floor: bool, lease: Lease | None) -> CacheFull:
        """Under cond: why make_room cannot make room. "pinned" when what other running queries pin (or downloads
        in flight reserve) would make room once released: a retry helps. Else the disk's free-space floor (other
        files fill the disk) or the cap (this query's own data does not fit): a retry does not."""
        own: dict[int, np.ndarray] = {}
        for st, c in lease.held if lease is not None else []:
            np.add.at(own.setdefault(id(st), np.zeros(st.chunks, np.int64)), c, 1)
        others = 0
        for m in self.mirrors:
            for st in m.files.values():
                mine = own.get(id(st))
                others += int(st.cnt[(st.pins - mine if mine is not None else st.pins) > 0].sum()) * PAGE
        held = (
            f"the S3 cache holds {self.used / 1e9:.1f} GB (cap {self.max_bytes / 1e9:.0f} GB, keeps "
            f"{self.min_free / 1e9:.0f} GB free; {free / 1e9:.0f} GB free now) and cannot free {excess / 1e9:.2f} GB"
        )
        if evictable + others + self.reserved >= excess and (others or self.reserved):
            reserved = f" and {self.reserved / 1e9:.1f} GB reserved by downloads" if self.reserved else ""
            msg = f"{held}: {others / 1e9:.1f} GB are pinned by running queries{reserved}; retry in {RETRY_AFTER_S} s"
            return CacheFull(msg, "pinned", RETRY_AFTER_S)
        if floor:
            msg = (
                f"{held}: the disk's free-space floor is reached (other files leave {free / 1e9:.1f} GB free, the "
                f"floor is {self.min_free / 1e9:.0f} GB, this query needs {need / 1e9:.2f} GB more); free disk space "
                "or lower EARTHGREP_MIRROR_MIN_FREE_GB"
            )
            return CacheFull(msg, "floor")
        return CacheFull(f"{held}: this query's own data does not fit under the cap; name fewer regions", "cap")

    def stats(self) -> dict:
        """For /health: a snapshot read without the lock (start-up registration and evictions may hold it for
        seconds; the health probe has 2 s). Plain ints, so a value may be one update old, never torn."""
        used, reserved, evicted = self.used, self.reserved, self.evicted
        free = None
        if self.root is not None:
            d = self.root
            while not d.exists() and d != d.parent:  # the mirror directory may not exist yet
                d = d.parent
            try:
                free = self.free(d)
            except OSError:
                free = None
        return {
            "used_gb": round(used / 1e9, 3),
            "used_bytes": used,
            "reserved_bytes": reserved,
            "max_gb": round(self.max_bytes / 1e9, 3) if math.isfinite(self.max_bytes) else None,
            "min_free_gb": round(self.min_free / 1e9, 3),
            "min_free_bytes": self.min_free,
            "free_gb": round(free / 1e9, 3) if free is not None else None,
            "free_bytes": free,
            "at_floor": free is not None and free - reserved <= self.min_free,  # fetches must evict (or fail: floor)
            "evicted_gb": round(evicted / 1e9, 3),
        }


def prune(root: Path, keep: dict[str, str]) -> list[Path]:
    """Delete the mirrors under root that are not {layer: build_id} of `keep` (an older build, or a layer that is on
    local disk now). Only directories that look like mirrors (.complete, or no manifest.json) are deleted."""
    gone = []
    for d in sorted(Path(root).iterdir()) if Path(root).is_dir() else []:
        if not d.is_dir() or not LAYER_RE.match(d.name):
            continue
        for b in sorted(d.iterdir()):
            mirror_like = (b / ".complete").is_file() or not (b / "manifest.json").is_file()
            if b.is_dir() and keep.get(d.name) != b.name and mirror_like:
                shutil.rmtree(b, ignore_errors=True)
                gone.append(b)
    if gone:
        log.info("mirrors pruned", extra={"paths": [str(g) for g in gone]})
    return gone


Job = tuple[Region, int, int, int, int]  # region, start byte, end byte, first page, page end


class Mirror:
    """A sparse local copy of one S3 build (see the module docstring). `cache` is shared by all mirrors of the
    service; None = a private one without limits.

    `only` (hot/cold tiers, docs/hot-cold-tiers.md): the mirror holds just these regions of a build whose other
    regions are on local disk (the cold regions of a local layer). Its fetches skip every other region, so a plan
    over hot and cold regions downloads only the cold part."""

    def __init__(
        self,
        store: Store,
        root: Path,
        layer: str,
        build_id: str,
        threads: int = 64,
        max_gap: int = 256 << 10,
        cache: MirrorCache | None = None,
        only: Collection[str] | None = None,
        prefix: str = "index",
        extra: Sequence[str] = (),
    ) -> None:
        self.store, self.layer, self.build_id = store, layer, build_id
        self.key = f"{prefix.strip('/')}/{layer}/{build_id}"
        self.extra = [k.strip("/") for k in extra if k.strip("/") != self.key]
        self.src: dict[str, str] = {}  # file name -> key of the build it is read from, when not self.key
        self.path = Path(root) / layer / build_id
        self.threads, self.max_gap = threads, max_gap
        self.only = frozenset(only) if only is not None else None
        self.lock = threading.Lock()  # materialize
        self.files: dict[str, Region] = {}  # file name ("US-MA.bin") -> what of it is on disk
        self.cache = cache if cache is not None else MirrorCache()
        self.cache.register(self)

    def covers(self, region: str) -> bool:
        return self.only is None or region in self.only

    def data_files(self) -> list[Path]:
        """The sparse data files on disk (load_state): every region's .bin."""
        return sorted(self.path.glob("*.bin"))

    def load_state(self) -> int:
        """At registration: delete an old-format mirror, load the bitmaps of a finished one. Returns bytes on disk."""
        if not (self.path / ".complete").is_file():
            return 0
        fmt = self.path / ".format"
        if not fmt.is_file() or fmt.read_text().strip() != FORMAT:
            log.info("old mirror format deleted", extra={"path": str(self.path)})
            shutil.rmtree(self.path, ignore_errors=True)
            return 0
        total = 0
        for f in self.data_files():
            st = Region(f)
            freed = st.reclaim()
            if freed:
                log.info("mirror reclaimed", extra={"path": str(f), "bytes": freed})
            if st.cnt.any():
                self.files[f.name] = st
                total += st.bytes
        return total

    def _sources_done(self) -> bool:
        """.sources.json lists this mirror's extra builds (a supplement that appears later re-materializes)."""
        f = self.path / ".sources.json"
        if not f.is_file():
            return not self.extra
        try:
            got = json.loads(f.read_text())
        except ValueError:
            return False
        if got.get("extra") != self.extra:
            return False
        self.src = dict(got.get("files") or {})
        return True

    def materialize(self) -> Path:
        """Download the small files and create the sparse .bin files (once; markers .format, .complete). A mirror of
        `only` some regions creates each of them that is not there yet, also after .complete (the set may grow); so
        does one whose extra builds changed (.sources.json). Files already there keep what they hold."""
        with self.lock:
            if (
                (self.path / ".complete").is_file()
                and (self.only is None or all((self.path / f"{r}.bin").is_file() for r in self.only))
                and self._sources_done()
            ):
                return self.path
            done = (self.path / ".complete").is_file()  # keep its region files (and what they hold)
            self.path.mkdir(parents=True, exist_ok=True)
            raw = self.store.get(f"{self.key}/manifest.json")
            manifest = json.loads(raw)
            src: dict[str, str] = {}
            if self.extra:
                manifest = self._merge(manifest, src)
                raw = json.dumps(manifest).encode()
            regions = [r for r in manifest["regions"] if self.covers(r)]
            regions = [
                r for r in regions if not ((self.only is not None or done) and (self.path / f"{r}.bin").is_file())
            ]
            names = ["centroids.f32"] + [f"{r}.offsets" for r in regions]

            def pull(name: str) -> None:
                (self.path / name).write_bytes(self.store.get(f"{src.get(name, self.key)}/{name}"))

            with ThreadPoolExecutor(self.threads) as pool:
                list(pool.map(pull, names))
            for r in regions:
                off = np.fromfile(self.path / f"{r}.offsets", dtype="<u8").reshape(-1, 2).astype(np.int64)
                size = int(off[-1, 0] + off[-1, 1] * ROW_BYTES) if len(off) else 0
                for side in ("pages", "used"):  # a rerun after a crash: start with nothing accounted
                    (self.path / f"{r}.{side}").unlink(missing_ok=True)
                tmp = self.path / f".{r}.bin.tmp"
                with open(tmp, "ab") as f:
                    f.truncate(size)
                tmp.replace(self.path / f"{r}.bin")  # last: a region whose .bin exists is complete
            (self.path / "manifest.json").write_bytes(raw)  # last but the markers: load_build needs it
            (self.path / ".format").write_text(FORMAT)
            (self.path / ".sources.json").write_text(json.dumps({"extra": self.extra, "files": src}))
            (self.path / ".complete").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            self.src = src
            return self.path

    def _merge(self, manifest: dict, src: dict[str, str]) -> dict:
        """The build's manifest plus the regions of the extra builds it lacks (first build that has one wins, as
        history.share.region_keys); `src` gets each added region's file names -> its build key."""
        m = dict(manifest)
        listed = m["regions"]
        regions = dict(listed) if isinstance(listed, dict) else {r: {} for r in listed}
        served = list(m.get("served_regions") or [r for r in regions if r != NONE_REGION])
        added: dict[str, list[str]] = {}
        for key in self.extra:
            em = json.loads(self.store.get(f"{key}/manifest.json"))
            elisted = em["regions"]
            emeta = elisted if isinstance(elisted, dict) else {r: {} for r in elisted}
            for r, meta in emeta.items():
                if r in regions:
                    continue
                regions[r] = meta
                src[f"{r}.bin"] = src[f"{r}.offsets"] = key
                added.setdefault(key, []).append(r)
            eserved = em.get("served_regions") or [r for r in emeta if r != NONE_REGION]
            served += [r for r in eserved if r in emeta and src.get(f"{r}.bin") == key]
        m["regions"] = regions if isinstance(listed, dict) else list(regions)
        m["served_regions"] = served
        m["sources"] = {"build": self.key, "added": added}
        if added:
            log.info("layer joined", extra={"layer": self.layer, "added": {k: len(v) for k, v in added.items()}})
        return m

    def file(self, name: str) -> Region:
        """Under cache.cond."""
        if name not in self.files:
            self.files[name] = Region(self.path / name)
        return self.files[name]

    def fetch(
        self,
        build: Build,
        p: Plan,
        max_bytes: int | None = None,
        scope: Scope | None = None,
        lease: Lease | None = None,
    ) -> dict:
        """Download what a scan of the plan reads (plan_pages: with a masked scope only its cells) and is not on
        disk yet; its chunks stay pinned by `lease` (None: only during this call). Returns {requests, bytes, evicted,
        ms}. Raises TooMuchData if that is more than max_bytes, CacheFull if the cache cannot make room; either way
        before downloading anything."""
        return self.fetch_pages(build, plan_pages(build, p, scope), max_bytes, lease)

    def fetch_ids(
        self, build: Build, regions: list[int], max_bytes: int | None = None, lease: Lease | None = None
    ) -> dict:
        """Download the cell ids of the regions (what a polygon mask is made from), like fetch()."""
        return self.fetch_pages(build, id_pages(build, regions), max_bytes, lease)

    def fetch_pages(
        self, build: Build, pages: dict[int, np.ndarray], max_bytes: int | None = None, lease: Lease | None = None
    ) -> dict:
        """fetch() for {region index: pages}; regions this mirror does not cover (hot ones) are skipped."""
        files = {f"{build.regions[r]}.bin": pg for r, pg in pages.items() if self.covers(build.regions[r])}
        return self.fetch_files(files, max_bytes, lease)

    def fetch_files(
        self, pages: dict[str, np.ndarray], max_bytes: int | None = None, lease: Lease | None = None
    ) -> dict:
        """Download the pages ({file name: sorted page numbers}) that are not on disk yet, pinned by `lease`."""
        t0 = time.perf_counter()
        own = lease is None
        lease = lease if lease is not None else self.cache.lease()
        stats = {"requests": 0, "bytes": 0, "evicted": 0}
        try:
            first = True
            while True:
                waits = self._plan_jobs(pages, max_bytes, lease, first, stats)
                first = False
                if not waits:
                    break
                with self.cache.cond:  # pages another fetch is downloading: wait, then take over what it failed
                    while any(st.busy[pg].any() for st, pg in waits):
                        self.cache.cond.wait(1.0)
        finally:
            if own:
                lease.release()
        lease.requests += stats["requests"]
        lease.bytes += stats["bytes"]
        return stats | {"ms": round((time.perf_counter() - t0) * 1e3, 1)}

    def _plan_jobs(
        self, pages: dict[str, np.ndarray], max_bytes: int | None, lease: Lease, first: bool, stats: dict
    ) -> list[tuple[Region, np.ndarray]]:
        """One round of fetch_pages: pin, make room, download the missing pages no other fetch is downloading.
        Returns the pages other fetches were downloading."""
        cond = self.cache.cond
        jobs: list[Job] = []
        waits: list[tuple[Region, np.ndarray]] = []
        owned: list[tuple[Region, np.ndarray]] = []
        with cond:
            regs = [(self.file(name), pg) for name, pg in pages.items()]
            missing = 0
            for st, pg in regs:
                miss = pg[~st.have[pg]]
                missing += int(np.minimum(st.size - miss * PAGE, PAGE).sum())
                busy = st.busy[miss]
                if busy.any():
                    waits.append((st, miss[busy]))
                mine = miss[~busy] * PAGE
                for _i0, _i1, a, b in _runs(mine, np.minimum(mine + PAGE, st.size), self.max_gap):
                    for a2 in range(a, b, MAX_REQUEST):
                        b2 = min(b, a2 + MAX_REQUEST)
                        jobs.append((st, a2, b2, a2 // PAGE, (b2 - 1) // PAGE + 1))
            if first and max_bytes is not None and missing > max_bytes:
                cap = f"cap {max_bytes / 1e9:.1f} GB"
                raise TooMuchData(f"{missing / 1e9:.1f} GB to read from S3 for {self.layer}, {cap}")
            if first:
                for st, pg in regs:
                    lease.pin(st, pg // CHUNK_PAGES)
            need = 0
            for st, _a, _b, p0, p1 in jobs:
                lease.pin(st, np.arange(p0 // CHUNK_PAGES, (p1 - 1) // CHUNK_PAGES + 1))  # gaps are written too
                take = np.flatnonzero(~st.have[p0:p1] & ~st.busy[p0:p1]) + p0
                st.busy[take] = True
                owned.append((st, take))
                need += len(take) * PAGE
            try:
                stats["evicted"] += self.cache.make_room(need, self.path, lease)
            except CacheFull:
                for st, take in owned:
                    st.busy[take] = False
                cond.notify_all()
                raise
            self.cache.reserved += need
        try:
            if jobs:
                self._download(jobs)
                stats["requests"] += len(jobs)
                stats["bytes"] += sum(b - a for _, a, b, _, _ in jobs)
        finally:
            with cond:
                for st, take in owned:
                    st.busy[take] = False
                self.cache.reserved -= need
                for st, _ in regs:
                    st.save()
                cond.notify_all()
        return waits

    def _download(self, jobs: list[Job]) -> None:
        # One descriptor per file, not per job: a file usually has several jobs, and a dict built per job kept only the
        # last descriptor of each file and never closed the others (14 Dec 2026: ~22,000 leaked on US-TX.bin, then
        # "Too many open files").
        fds: dict[int, int] = {}
        try:
            for st, *_ in jobs:
                if id(st) not in fds:
                    fds[id(st)] = os.open(st.path, os.O_WRONLY)

            def one(job: Job) -> None:
                st, a, b, p0, p1 = job
                data = self.store.get_range(f"{self.src.get(st.path.name, self.key)}/{st.path.name}", a, b)
                if len(data) != b - a:
                    raise OSError(f"{st.path.name}: got {len(data)} of {b - a} bytes at {a}")
                os.pwrite(fds[id(st)], data, a)
                with self.cache.cond:  # only after the bytes are written
                    self.cache.used += st.mark(p0, p1)

            with ThreadPoolExecutor(self.threads) as pool:
                list(pool.map(one, jobs))
        finally:
            for fd in fds.values():
                os.close(fd)


class StoreMirror(Mirror):
    """Sparse local copies of the change store's files of its cold regions (earthgrep_search.history.store, hot/cold
    tiers: docs/hot-cold-tiers.md): <root>/history/<build_id>/, filled from <store>/<key>/ page by page like a layer
    mirror's .bin files and sharing its cache (cap, free-space floor, eviction). Per cold region: <region>.clusters
    whole (a few KB), <region>.ids and <region>.<year> sparse."""

    def __init__(
        self,
        store: Store,
        root: Path,
        key: str,
        build_id: str,
        threads: int = 64,
        max_gap: int = 256 << 10,
        cache: MirrorCache | None = None,
    ) -> None:
        self.store, self.layer, self.build_id = store, "history", build_id
        self.key = key.strip("/")
        self.path = Path(root) / "history" / build_id
        self.threads, self.max_gap = threads, max_gap
        self.only = None
        self.extra, self.src = [], {}
        self.lock = threading.Lock()
        self.files = {}
        self.cache = cache if cache is not None else MirrorCache()
        for old in self.path.parent.glob("*") if self.path.parent.is_dir() else []:  # older store builds' copies
            if old.is_dir() and old != self.path:
                shutil.rmtree(old, ignore_errors=True)
                log.info("store mirror pruned", extra={"path": str(old)})
        self.path.mkdir(parents=True, exist_ok=True)
        if not (self.path / ".complete").is_file():
            (self.path / ".format").write_text(FORMAT)
            (self.path / ".complete").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        self.cache.register(self)

    def data_files(self) -> list[Path]:
        skip = (".pages", ".used", ".clusters", ".json")
        return sorted(
            f for f in self.path.iterdir() if f.is_file() and not f.name.startswith(".") and f.suffix not in skip
        )

    def prepare_region(self, region: str, rows: int, years: list[int]) -> None:
        """The region's .clusters (downloaded whole) and its sparse .ids and year files, once."""
        with self.lock:
            sizes = {f"{region}.ids": rows * 8} | {f"{region}.{y}": rows * DIM for y in years}
            for name, size in sizes.items():
                if not (self.path / name).is_file():
                    for side in ("pages", "used"):
                        (self.path / f"{name}.{side}").unlink(missing_ok=True)
                    tmp = self.path / f".{name}.tmp"
                    with open(tmp, "ab") as f:
                        f.truncate(size)
                    tmp.replace(self.path / name)
            name = f"{region}.clusters"
            if not (self.path / name).is_file():
                tmp = self.path / f".{name}.tmp"
                tmp.write_bytes(self.store.get(f"{self.key}/{name}"))
                tmp.replace(self.path / name)  # last: the region is ready

    def fetch_rows(
        self,
        spans: dict[str, tuple[np.ndarray, np.ndarray]],
        width: dict[str, int],
        max_bytes: int | None,
        lease: Lease,
    ) -> dict:
        """Download rows of store files: {file name: (first rows, row ends)}, `width` = bytes per row of each file."""
        pages = {}
        for name, (a, b) in spans.items():
            w = width[name]
            pg = span_pages(np.asarray(a, np.int64) * w, np.asarray(b, np.int64) * w)
            if len(pg):
                pages[name] = pg
        return self.fetch_files(pages, max_bytes, lease)


def find_store_key(store: Store, build_id: str, prefix: str = "history/build") -> str | None:
    """The S3 key (<prefix>/<run>/store) of the change store with this build id, newest run first; None if none."""
    for run in reversed(store.list_dirs(prefix)):
        key = f"{prefix}/{run}/store"
        if not store.exists(f"{key}/manifest.json"):
            continue
        try:
            if json.loads(store.get(f"{key}/manifest.json")).get("build_id") == build_id:
                return key
        except ValueError:
            continue
    return None
