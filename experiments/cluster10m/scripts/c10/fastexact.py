"""Fast exact search (atlas P0.5): many unit queries scored against int8 cells in ONE pass, top-k per query.

Scoring: (v * |v|) . (q / 127.5^2) = the README de-quantisation dotted with q (as bench40m.exact). Per block of BLOCK
cells: int8 -> float32, v*|v| in place, one GEMM (nq x 64) @ (64 x BLOCK) giving one contiguous score row per query;
then an incremental per-query top-k: a vectorised row maximum skips every query whose block cannot beat its running
k-th score (threshold); until a query holds k candidates its block top is taken with argpartition, afterwards only
cells above the threshold are kept, compacted when the list passes 2k. The full queries x cells score matrix is never
materialised (the first version, which filtered a cells x queries matrix, spent ~90 % of its time in that filter). Blocks come from
- resident levels (40, 20, 80, 160 m): valid cells only, contiguous on the SSD (prep: python -m c10.fastexact prep
  --level L), memory-mapped, so after the first pass they stay in the page cache;
- 10 m: the tile files, read by READERS threads (double-buffered through a queue), masked cells dropped per chunk.
Ids are internal ids (tile number << 32 | row-major offset) in the subset's LayerView order.
"""

import argparse
import json
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from c10.common import DATA, log, write_json

SCALE = np.float32(1 / 127.5**2)
BLOCK = 1 << 18
CHUNK_ROWS = 1 << 20  # 10 m tile reads: 64 MB per read
MASKED = -128


class TopK:
    """Exact top-k per query over a stream of (scores (b, nq), ids (b,)) blocks."""

    def __init__(self, nq: int, k: int, shared: np.ndarray | None = None) -> None:
        """shared: a per-query threshold array shared by all workers' TopK (the best k-th score any worker holds):
        a cell below it cannot be in the global top k, so every worker filters by it (far fewer candidates)."""
        self.nq, self.k = nq, k
        self.thr = np.full(nq, -np.inf, np.float32)
        self.shared = shared if shared is not None else np.full(nq, -np.inf, np.float32)
        self.s: list[list[np.ndarray]] = [[] for _ in range(nq)]
        self.i: list[list[np.ndarray]] = [[] for _ in range(nq)]
        self.n = np.zeros(nq, np.int64)

    def _compact(self, j: int) -> None:
        if not self.s[j]:  # this worker kept nothing for the query (all its cells were below the shared threshold)
            return
        s = np.concatenate(self.s[j])
        i = np.concatenate(self.i[j])
        if len(s) > self.k:
            keep = np.argpartition(-s, self.k - 1)[: self.k]
            s, i = s[keep], i[keep]
        self.s[j], self.i[j], self.n[j] = [s], [i], len(s)
        if len(s) >= self.k:
            self.thr[j] = s.min()
            if self.thr[j] > self.shared[j]:  # values only grow; a stale read is merely less selective
                self.shared[j] = self.thr[j]

    def update(self, St: np.ndarray, ids: np.ndarray) -> None:
        """St: scores (nq, b), one contiguous row per query. Queries whose block maximum does not beat their
        threshold are skipped without touching their row (after the first blocks, most are)."""
        b = St.shape[1]
        if b == 0:
            return
        thr = np.maximum(self.thr, self.shared)
        bmax = St.max(axis=1)
        for j in np.flatnonzero(bmax > thr):
            row = St[j]
            if np.isinf(thr[j]):  # nobody holds k cells for this query yet: take this block's best k
                take = min(self.k, b)
                idx = np.argpartition(-row, take - 1)[:take] if take < b else np.arange(b)
            else:
                idx = np.flatnonzero(row > thr[j])
            self.s[j].append(row[idx])
            self.i[j].append(ids[idx])
            self.n[j] += len(idx)
            if self.n[j] >= self.k and (np.isinf(self.thr[j]) or self.n[j] > 2 * self.k):
                self._compact(j)

    def merge(self, other: "TopK") -> None:
        for j in range(self.nq):
            self.s[j] += other.s[j]
            self.i[j] += other.i[j]
            self.n[j] += other.n[j]
            self._compact(j)

    def result(self) -> tuple[np.ndarray, np.ndarray]:
        ids = np.full((self.nq, self.k), -1, np.int64)
        sc = np.full((self.nq, self.k), -np.inf, np.float32)
        for j in range(self.nq):
            self._compact(j)
            if not self.s[j]:
                continue
            s, i = self.s[j][0], self.i[j][0]
            o = np.lexsort((i, -s))  # score descending, ties by smaller id (bench40m convention)
            ids[j, : len(o)], sc[j, : len(o)] = i[o], s[o]
        return ids, sc


def resident_dir(level: int, tag: str = "all") -> Path:
    return DATA / "resident" / f"l{level}-{tag}"


def prep_resident(level: int, tag: str = "all", tiles: list[int] | None = None) -> dict:
    """Valid cells of the subset (or of some tile numbers) at a level, contiguous: vectors.npy (n, 64) int8,
    ids.npy (n,) (full-subset tile numbering), tiles.json (stored tile numbers and their start rows)."""
    from c10.st import layer

    lay = layer(level)
    out = resident_dir(level, tag)
    out.mkdir(parents=True, exist_ok=True)
    todo = list(range(len(lay.tiles))) if tiles is None else list(tiles)
    n = sum(lay.tiles[t].valid_cells for t in todo)
    vec = np.lib.format.open_memmap(out / "vectors.npy", mode="w+", dtype=np.int8, shape=(n, 64))
    ids = np.lib.format.open_memmap(out / "ids.npy", mode="w+", dtype=np.int64, shape=(n,))
    starts, pos, t0 = [], 0, time.time()
    for t in todo:
        v = np.asarray(lay.vectors(t))
        ok = np.flatnonzero(v[:, 0] != MASKED)
        vec[pos : pos + len(ok)] = v[ok]
        ids[pos : pos + len(ok)] = (np.int64(t) << 32) | ok
        starts.append(pos)
        pos += len(ok)
    vec.flush()
    ids.flush()
    meta = {"level": level, "tag": tag, "n": n, "tile_numbers": todo, "tile_ids": [lay.tile_ids[t] for t in todo],
            "starts": starts + [pos], "s": round(time.time() - t0, 1)}
    write_json(out / "tiles.json", meta)
    return meta


def resident_blocks(level: int, tiles: list[int] | None = None, tag: str = "all"):
    """Blocks of a resident array, optionally only some (full-subset) tile numbers, e.g. the TEST tiles."""
    d = resident_dir(level, tag)
    meta = json.loads((d / "tiles.json").read_text())
    vec = np.load(d / "vectors.npy", mmap_mode="r")
    ids = np.load(d / "ids.npy", mmap_mode="r")
    st = meta["starts"]
    stored = meta.get("tile_numbers", list(range(len(st) - 1)))
    where = {t: i for i, t in enumerate(stored)}
    ranges = [(st[where[t]], st[where[t] + 1]) for t in (tiles if tiles is not None else stored)]
    for a, b in ranges:
        for s in range(a, b, BLOCK):
            e = min(b, s + BLOCK)
            yield vec[s:e], ids[s:e]


def stream_blocks(level: int, tiles: list[int] | None = None, readers: int = 16):
    """Blocks of a level read from its tile files by `readers` threads (10 m)."""
    from c10.st import layer

    lay = layer(level)
    todo = list(tiles if tiles is not None else range(len(lay.tiles)))
    jobs = queue.Queue()
    for t in todo:
        m = lay.tiles[t]
        for s in range(0, m.n_cells, CHUNK_ROWS):
            jobs.put((t, s, min(m.n_cells, s + CHUNK_ROWS)))
    out: queue.Queue = queue.Queue(maxsize=4 * readers)
    paths = {t: lay.layer_dir / lay.tiles[t].zone / f"{lay.tiles[t].tile_id}.npy" for t in todo}
    header = {}

    def reader() -> None:
        while True:
            try:
                t, s, e = jobs.get_nowait()
            except queue.Empty:
                out.put(None)
                return
            p = paths[t]
            if t not in header:
                with p.open("rb") as fh:
                    np.lib.format.read_magic(fh)
                    np.lib.format.read_array_header_1_0(fh)
                    header[t] = fh.tell()
            with p.open("rb") as fh:
                fh.seek(header[t] + s * 64)
                v = np.fromfile(fh, dtype=np.int8, count=(e - s) * 64).reshape(-1, 64)
            ok = np.flatnonzero(v[:, 0] != MASKED)
            if len(ok):
                out.put((v[ok], (np.int64(t) << 32) | (ok + s)))

    threads = [threading.Thread(target=reader, daemon=True) for _ in range(readers)]
    for th in threads:
        th.start()
    done = 0
    while done < readers:
        item = out.get()
        if item is None:
            done += 1
            continue
        v, ids = item
        for s in range(0, len(v), BLOCK):
            yield v[s : s + BLOCK], ids[s : s + BLOCK]


def search(blocks, Q: np.ndarray, k: int, workers: int = 48) -> tuple[np.ndarray, np.ndarray, dict]:
    """Exact top-k of unit queries Q (nq, 64) over a block stream; returns (ids, scores, stage timings)."""
    qs = np.ascontiguousarray(np.asarray(Q, np.float32) * SCALE)  # (nq, 64)
    nq = qs.shape[0]
    feed: queue.Queue = queue.Queue(maxsize=2 * workers)
    stats = {"convert_s": 0.0, "gemm_s": 0.0, "topk_s": 0.0, "cells": 0, "wait_s": 0.0}
    lock = threading.Lock()
    states = []

    shared = np.full(nq, -np.inf, np.float32)

    def work() -> None:
        st = TopK(nq, k, shared)
        loc = {"convert_s": 0.0, "gemm_s": 0.0, "topk_s": 0.0, "cells": 0, "wait_s": 0.0}
        while True:
            t0 = time.time()
            item = feed.get()
            loc["wait_s"] += time.time() - t0
            if item is None:
                break
            v, ids = item
            t1 = time.time()
            f = np.asarray(v, dtype=np.float32)
            np.multiply(f, np.abs(f), out=f)
            t2 = time.time()
            S = qs @ f.T  # (nq, b): one contiguous score row per query
            t3 = time.time()
            st.update(S, np.asarray(ids))
            t4 = time.time()
            loc["convert_s"] += t2 - t1
            loc["gemm_s"] += t3 - t2
            loc["topk_s"] += t4 - t3
            loc["cells"] += len(ids)
        with lock:
            states.append(st)
            for key, val in loc.items():
                stats[key] += val

    threads = [threading.Thread(target=work) for _ in range(workers)]
    t0 = time.time()
    for th in threads:
        th.start()
    read_wait = 0.0
    tr = time.time()
    for blk in blocks:
        t1 = time.time()
        read_wait += t1 - tr
        feed.put(blk)
        tr = time.time()
    for _ in threads:
        feed.put(None)
    for th in threads:
        th.join()
    scan_s = time.time() - t0
    t1 = time.time()
    base = states[0]
    for st in states[1:]:
        base.merge(st)
    ids, sc = base.result()
    stats.update({"scan_s": round(scan_s, 2), "merge_s": round(time.time() - t1, 2), "workers": workers, "nq": nq,
                  "k": k, "producer_s": round(read_wait, 2)})
    macs = stats["cells"] * nq * 64
    stats["gmac_per_s_wall"] = round(macs / scan_s / 1e9, 1)
    stats["gmac_per_s_gemm_thread_sum"] = round(macs / max(stats["gemm_s"], 1e-9) / 1e9, 1)
    stats["cells_per_s"] = round(stats["cells"] / scan_s)
    return ids, sc, stats


_MP: dict = {}


def _mp_scan(part: tuple[int, list[tuple[int, int]]]) -> tuple[list, list, dict]:
    """Process worker: scan its row ranges of a resident array; returns per-query candidate ids and scores."""
    from multiprocessing import shared_memory

    wid, ranges = part
    shm = shared_memory.SharedMemory(name=_MP["shm"])
    shared = np.ndarray((_MP["nq"],), np.float32, buffer=shm.buf)
    ids = np.load(_MP["dir"] / "ids.npy", mmap_mode="r")
    st = TopK(_MP["nq"], _MP["k"], shared)
    qs = _MP["qs"]
    loc = {"convert_s": 0.0, "gemm_s": 0.0, "topk_s": 0.0, "cells": 0, "read_s": 0.0}
    vpath = _MP["dir"] / "vectors.npy"
    with vpath.open("rb") as fh:  # header size of the .npy, then plain preads of whole blocks (no page faults)
        np.lib.format.read_magic(fh)
        np.lib.format.read_array_header_1_0(fh)
        hdr = fh.tell()
    fd = os.open(vpath, os.O_RDONLY)
    buf = np.empty((BLOCK, 64), np.int8)
    for a, b in ranges:
        for s in range(a, b, BLOCK):
            e = min(b, s + BLOCK)
            t0 = time.time()
            v = buf[: e - s]
            n = os.preadv(fd, [memoryview(v).cast("B")], hdr + s * 64)
            if n != (e - s) * 64:
                raise OSError(f"short read {n} at row {s}")
            t1 = time.time()
            loc["read_s"] += t1 - t0
            f = v.astype(np.float32)
            np.multiply(f, np.abs(f), out=f)
            t2 = time.time()
            S = qs @ f.T
            t3 = time.time()
            st.update(S, np.asarray(ids[s:e]))
            loc["convert_s"] += t2 - t1
            loc["gemm_s"] += t3 - t2
            loc["topk_s"] += time.time() - t3
            loc["cells"] += e - s
    ci, cs = [], []
    for j in range(_MP["nq"]):
        st._compact(j)
        if st.s[j]:
            # cells below the (final) shared threshold cannot be in the global top k: drop them before the merge
            keep = st.s[j][0] >= shared[j]
            ci.append(st.i[j][0][keep])
            cs.append(st.s[j][0][keep])
        else:
            ci.append(np.empty(0, np.int64))
            cs.append(np.empty(0, np.float32))
    os.close(fd)
    del shared
    shm.close()
    return ci, cs, loc


def search_resident(level: int, tiles: list[int] | None, Q: np.ndarray, k: int, tag: str = "all",
                    procs: int = 24) -> tuple[np.ndarray, np.ndarray, dict]:
    """search() over a resident array with worker PROCESSES (the per-query top-k bookkeeping is Python code; in
    threads it serialised on the GIL: ~95 % of the 10 m pass). Each process scans a contiguous share of the selected
    rows with its own TopK; the per-query threshold is shared through shared memory; the parent merges."""
    from multiprocessing import get_context, shared_memory

    d = resident_dir(level, tag)
    meta = json.loads((d / "tiles.json").read_text())
    st_ = meta["starts"]
    stored = meta.get("tile_numbers", list(range(len(st_) - 1)))
    where = {t: i for i, t in enumerate(stored)}
    ranges = [(st_[where[t]], st_[where[t] + 1]) for t in (tiles if tiles is not None else stored)]
    total = sum(b - a for a, b in ranges)
    share = -(-total // procs)
    parts, cur, acc = [], [], 0
    for a, b in ranges:  # split the selected rows into procs contiguous shares
        while a < b:
            take = min(b - a, share - acc)
            cur.append((a, a + take))
            acc += take
            a += take
            if acc >= share:
                parts.append(cur)
                cur, acc = [], 0
    if cur:
        parts.append(cur)
    qs = np.ascontiguousarray(np.asarray(Q, np.float32) * SCALE)
    nq = len(qs)
    shm = shared_memory.SharedMemory(create=True, size=max(4, 4 * nq))
    shared = np.ndarray((nq,), np.float32, buffer=shm.buf)
    shared[:] = -np.inf
    _MP.update(shm=shm.name, nq=nq, k=k, qs=qs, dir=d)
    t0 = time.time()
    try:
        with get_context("fork").Pool(len(parts)) as pool:
            res = pool.map(_mp_scan, list(enumerate(parts)), chunksize=1)
    finally:
        del shared
        shm.close()
        shm.unlink()
    scan_s = time.time() - t0
    t1 = time.time()
    ids = np.full((nq, k), -1, np.int64)
    sc = np.full((nq, k), -np.inf, np.float32)

    def merge_one(j: int) -> None:
        s_ = np.concatenate([r[1][j] for r in res])
        i_ = np.concatenate([r[0][j] for r in res])
        if len(s_) > k:
            keep = np.argpartition(-s_, k - 1)[:k]
            s_, i_ = s_[keep], i_[keep]
        oo = np.lexsort((i_, -s_))
        ids[j, : len(oo)], sc[j, : len(oo)] = i_[oo], s_[oo]

    with ThreadPoolExecutor(32) as tp:
        list(tp.map(merge_one, range(nq)))
    stats = {key: round(sum(r[2][key] for r in res), 1) for key in ("read_s", "convert_s", "gemm_s", "topk_s")}
    cells = sum(r[2]["cells"] for r in res)
    stats.update({"cells": cells, "scan_s": round(scan_s, 2), "merge_s": round(time.time() - t1, 2), "procs": len(parts),
                  "nq": nq, "k": k, "gmac_per_s_wall": round(cells * nq * 64 / scan_s / 1e9, 1),
                  "cells_per_s": round(cells / scan_s)})
    return ids, sc, stats


MAX_Q_PER_PASS = 256  # each pass returns up to k candidates per query per process: bound the parent's memory


def search_level(level: int, tiles: list[int] | None, Q: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray, dict]:
    """Exact top-k over a level's resident array (10 m: the TEST-tile array), process-parallel, in passes of at most
    MAX_Q_PER_PASS queries (720 queries x k = 320,000 in one pass needed > 500 GB: OOM-killed on 17 Oct)."""
    Q = np.asarray(Q, np.float32)
    parts = [search_resident(level, tiles, Q[a : a + MAX_Q_PER_PASS], k, tag="test" if level == 10 else "all")
             for a in range(0, len(Q), MAX_Q_PER_PASS)]
    st = dict(parts[0][2])
    if len(parts) > 1:
        scan = sum(p[2]["scan_s"] for p in parts)
        st.update(nq=len(Q), passes=len(parts), scan_s=round(scan, 2),
                  gmac_per_s_wall=round(st["cells"] * len(Q) * 64 / scan / 1e9, 1))
    return np.vstack([p[0] for p in parts]), np.vstack([p[1] for p in parts]), st


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("prep")
    pr.add_argument("--level", type=int, required=True)
    pr.add_argument("--split", help="only the tiles of this MAIN split (atlas labels/splits.json), e.g. test")
    args = p.parse_args()
    if args.cmd == "prep":
        tiles = None
        if args.split:
            sp = json.loads((DATA / "labels" / "splits.json").read_text())["tiles"]
            tiles = [i for i, t in enumerate(sp) if t["split"] == args.split]
        meta = prep_resident(args.level, args.split or "all", tiles)
        log("resident", **{k: v for k, v in meta.items() if k not in ("tile_ids", "starts")})


if __name__ == "__main__":
    main()
