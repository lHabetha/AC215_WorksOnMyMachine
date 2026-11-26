"""Change queries over the change store (docs/multiyear-change-store.md, built by earthgrep_search.history.build).

The store holds every cell whose vector in some older year is far from its newest one (min cos < tau), all nine years
of it, rows aligned across years and grouped by clusters of 9-year trajectories. Every other cell is treated as
unchanged, so it can neither gain nor lose a concept between two years (Anthony's change checks matched exact search
at tau 0.90).

A query (q, years A -> B, direction, the "is X" lines of both years) runs in three steps:
1. **Clusters.** For each cluster c and year Y, every member v has |q.v - q.c_Y| <= r_Y. So for "gained" (X in B, not
   in A) no member of c can qualify unless q.c_B + r_B >= line_B and q.c_A - r_A < line_A, and none can change by
   more than (q.c_B + r_B) - (q.c_A - r_A). Clusters that can qualify are ranked by that bound ("lost": the mirror).
2. **Rows.** Clusters are read best bound first, only their rows in the asked regions (contiguous slices of the year
   files), until `max_rows` rows. Each row gets its exact scores in A and B (and any conditions).
3. **Rank.** Rows past both lines and every condition are ranked by the change; the best ones become sites (the caller,
   earthgrep_search.sites). When the scan stopped because no unread cluster's bound could beat the k-th best change,
   the answer is exact ("exact": true in the stats).

Files may be split over several directories (the search box NVMe and an extra disk): each is looked up in order.

Hot/cold tiers (docs/hot-cold-tiers.md): a region whose files are in none of the directories (the box's sync leaves
the cold countries' files in S3), or that is forced cold, is read from S3 on demand: its .clusters is downloaded at
load, its .ids and year files are sparse copies in the S3 mirror (remote.StoreMirror) whose rows are fetched before a
query reads them. Without a store such a region is left out (it used to stop the whole store from loading).
"""

import json
import threading
import time
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM
from earthgrep.runlog import get_logger
from earthgrep_search.change import ChangeResult, Condition
from earthgrep_search.history.build import decode
from earthgrep_search.remote import Lease, MirrorCache, Store, StoreMirror, find_store_key

log = get_logger("search")


class HistoryStore:
    def __init__(
        self,
        dirs: list[Path],
        threads: int = 8,
        *,
        store: Store | None = None,
        mirror_root: Path | None = None,
        cache: MirrorCache | None = None,
        force_cold: Collection[str] = (),
        max_fetch_bytes: int | None = None,
        key: str | None = None,
    ) -> None:
        self.dirs = [Path(d) for d in dirs]
        m = json.loads(self.path("manifest.json").read_text())
        self.manifest = m
        self.build_id: str = m["build_id"]
        self.years: list[int] = list(m["years"])
        self.k: int = int(m["k"])
        self.threads = threads
        Y = len(self.years)
        self.centroids = np.fromfile(self.path("centroids.f16"), "<f2").reshape(self.k, Y, DIM)
        self.radius = np.fromfile(self.path("radius.f32"), "<f4").reshape(self.k, Y)
        regions = sorted(r for r, v in m["regions"].items() if v["rows"])
        self.rows = {r: int(m["regions"][r]["rows"]) for r in regions}
        force = set(force_cold)
        local = {r for r in regions if r not in force and self._find(f"{r}.clusters") is not None}
        self.cold: frozenset[str] = frozenset()
        self.mirror: StoreMirror | None = None
        self.max_fetch_bytes = max_fetch_bytes
        want = [r for r in regions if r not in local]
        self.cold_error: str | None = None  # why the cold regions could not be opened (GET /health)
        if want:
            self.mirror = self._open_cold(want, store, mirror_root, cache, key)
            self.cold = frozenset(want) if self.mirror is not None else frozenset()
            if self.mirror is None:  # forced-cold regions whose files are on disk stay searchable from there
                local |= {r for r in force if self._find(f"{r}.clusters") is not None}
        self.regions: list[str] = [r for r in regions if r in local or r in self.cold]
        # every (region, cluster) block in cluster order: entry e covers rows [first[e], first[e] + count[e]) of
        # region reg[e]; the blocks of cluster c are entries start[c] .. start[c + 1]
        regs, cls, firsts, counts = [], [], [], []
        for i, r in enumerate(self.regions):
            c = np.fromfile(self.region_path(r, "clusters"), "<u8").reshape(-1, 3).astype(np.int64)
            regs.append(np.full(len(c), i, np.int16))
            cls.append(c[:, 0])
            firsts.append(c[:, 1])
            counts.append(c[:, 2])
        cl = np.concatenate(cls) if cls else np.zeros(0, np.int64)
        order = np.argsort(cl, kind="stable")
        self.e_reg = np.concatenate(regs)[order] if regs else np.zeros(0, np.int16)
        self.e_first = np.concatenate(firsts)[order] if firsts else np.zeros(0, np.int64)
        self.e_count = np.concatenate(counts)[order] if counts else np.zeros(0, np.int64)
        self.start = np.searchsorted(cl[order], np.arange(self.k + 1))
        self._mm: dict[tuple[str, str], np.ndarray] = {}
        self._lock = threading.Lock()
        log.info(
            "history store loaded",
            extra={"build_id": self.build_id, "regions": len(self.regions), "blocks": len(cl), "dirs": len(self.dirs)}
            | {"cold": len(self.cold)},
        )

    def _open_cold(
        self,
        regions: list[str],
        store: Store | None,
        root: Path | None,
        cache: MirrorCache | None,
        key: str | None,
    ) -> StoreMirror | None:
        """The S3 copy of the cold regions (their .clusters downloaded, their data files sparse), or None. Its key:
        `key`, else the SOURCE file history-sync writes next to the copy, else the newest run of history/build/ with
        this build id."""
        try:
            if store is None or root is None:
                raise FileNotFoundError("no S3 store (EARTHGREP_STORE)")
            if not key and (src := self._find("SOURCE")) is not None:
                key = src.read_text().strip() or None
            key = key or find_store_key(store, self.build_id)
            if key is None:
                raise FileNotFoundError(f"no change store {self.build_id} in the S3 store")
            mirror = StoreMirror(store, root, key, self.build_id, cache=cache)
            with ThreadPoolExecutor(16) as pool:
                list(pool.map(lambda r: mirror.prepare_region(r, self.rows[r], self.years), regions))
        except Exception as e:  # the hot regions still work
            log.error("history cold regions unavailable", extra={"regions": len(regions), "error": repr(e)})
            self.cold_error = repr(e)[:500]
            return None
        log.info("history cold regions from S3", extra={"regions": len(regions), "key": key})
        return mirror

    def _find(self, name: str) -> Path | None:
        for d in self.dirs:
            if (d / name).is_file():
                return d / name
        return None

    def path(self, name: str) -> Path:
        got = self._find(name)
        if got is None and self.mirror is not None and (self.mirror.path / name).is_file():
            got = self.mirror.path / name
        if got is None:
            raise FileNotFoundError(f"{name} in none of {', '.join(map(str, self.dirs))}")
        return got

    def region_path(self, region: str, what: str) -> Path:
        """<region>.<what>: a cold region's from its S3 copy (sparse: fetch the rows you read first)."""
        if region in self.cold and self.mirror is not None:
            return self.mirror.path / f"{region}.{what}"
        return self.path(f"{region}.{what}")

    def fetch(self, blocks: dict[str, list[tuple[np.ndarray, np.ndarray]]], lease: Lease | None) -> dict:
        """Download rows of cold regions before they are read: {file name: [(first rows, row ends)]}."""
        if self.mirror is None or not blocks:
            return {"requests": 0, "bytes": 0}
        spans = {}
        for name, parts in blocks.items():
            a = np.concatenate([np.atleast_1d(x[0]) for x in parts]).astype(np.int64)
            b = np.concatenate([np.atleast_1d(x[1]) for x in parts]).astype(np.int64)
            o = np.argsort(a, kind="stable")
            spans[name] = (a[o], b[o])
        width = {n: 8 if n.endswith(".ids") else DIM for n in spans}
        return self.mirror.fetch_rows(spans, width, self.max_fetch_bytes, lease) if lease is not None else {}

    def fetch_ids(self, region: str, lease: Lease) -> dict:
        """Every cell id of a cold region (what its polygon grid is built from); nothing for a hot one."""
        if region not in self.cold:
            return {"requests": 0, "bytes": 0}
        m = self.rows[region]
        return self.fetch({f"{region}.ids": [(np.zeros(1, np.int64), np.full(1, m, np.int64))]}, lease)

    def column(self, region: str, what: str) -> np.ndarray:
        """Memory map of <region>.<what>: a year ([m, 64] int8) or "ids" ([m] uint64)."""
        key = (region, what)
        with self._lock:
            if key not in self._mm:
                m = self.rows[region]
                if what == "ids":
                    self._mm[key] = np.memmap(self.region_path(region, "ids"), "<u8", "r", shape=(m,))
                else:
                    self._mm[key] = np.memmap(self.region_path(region, what), np.int8, "r", shape=(m, DIM))
            return self._mm[key]

    def region_index(self, regions: list[str]) -> list[int]:
        """Store region numbers of ids like US-MA, country codes like US, or ALL (KeyError if one matches none)."""
        out: set[int] = set()
        for name in regions:
            if name == "ALL":
                return list(range(len(self.regions)))
            hit = [i for i, r in enumerate(self.regions) if r == name or r.split("-")[0] == name]
            if not hit:
                if name in self.manifest["regions"]:  # a served region without changed cells
                    continue
                raise KeyError(name)
            out.update(hit)
        return sorted(out)

    def change(
        self,
        q: np.ndarray,
        year_from: int,
        year_to: int,
        regions: list[str],
        *,
        direction: str,
        line_from: float,
        line_to: float,
        max_rows: int,
        top_cells: int,
        conditions: tuple[Condition, ...] = (),
        rows: dict[str, np.ndarray] | None = None,
        rank: str = "change",
        lease: Lease | None = None,
    ) -> ChangeResult:
        """The cells of `regions` that crossed the lines between the two years (module docstring). `rows` (a polygon
        scope, earthgrep_search.history.scope): {store region: sorted row numbers}; then only those rows are read and
        `regions` is ignored. `rank`: "change" ranks the cells by the score change; "thing" by the score in the year the
        cell must be X (gained: the later year, lost: the earlier), i.e. among the cells that crossed both lines, the
        ones most like X then. The result's `change` is the score change either way. Cold regions' rows are fetched
        from S3 batch by batch, pinned by `lease` (None: a lease of this call)."""
        if lease is None and self.mirror is not None:
            with self.mirror.cache.lease() as own:
                return self.change(
                    q, year_from, year_to, regions, direction=direction, line_from=line_from, line_to=line_to,
                    max_rows=max_rows, top_cells=top_cells, conditions=conditions, rows=rows, rank=rank, lease=own,
                )  # fmt: skip
        t0 = time.perf_counter()
        yf, yt = self.years.index(year_from), self.years.index(year_to)
        gained = direction == "gained"
        reg = self.region_index(regions) if rows is None else sorted(self.regions.index(r) for r in rows)
        sel: dict[int, np.ndarray] = {}  # a scope: store region -> its rows inside the polygon
        q = np.asarray(q, np.float32)
        cf = self.centroids[:, yf].astype(np.float32) @ q
        ct = self.centroids[:, yt].astype(np.float32) @ q
        rf, rt = self.radius[:, yf], self.radius[:, yt]
        thing = rank == "thing"
        if gained:  # X in `to`, not X in `from`
            possible = (ct + rt >= line_to) & (cf - rf < line_from)
            bound = (ct + rt) if thing else (ct + rt) - (cf - rf)
        else:
            possible = (cf + rf >= line_from) & (ct - rt < line_to)
            bound = (cf + rf) if thing else (cf + rf) - (ct - rt)
        # rows of each cluster inside the asked regions
        in_scope = np.zeros(len(self.regions), bool)
        in_scope[reg] = True
        if rows is None:
            e_rows = np.where(in_scope[self.e_reg], self.e_count, 0)
        else:  # each block's rows inside the polygon: a slice [e_lo, e_lo + e_rows) of the region's sorted list
            e_rows = np.zeros(len(self.e_reg), np.int64)
            e_lo = np.zeros(len(self.e_reg), np.int64)
            for r in reg:
                sel[r] = np.asarray(rows[self.regions[r]], np.int64)
                e = np.flatnonzero(self.e_reg == r)
                lo = np.searchsorted(sel[r], self.e_first[e])
                e_lo[e], e_rows[e] = lo, np.searchsorted(sel[r], self.e_first[e] + self.e_count[e]) - lo
        run = np.concatenate([[0], np.cumsum(e_rows)])
        rows_c = run[self.start[1:]] - run[self.start[:-1]]
        cand = np.flatnonzero(possible & (rows_c > 0))
        cand = cand[np.argsort(-bound[cand], kind="stable")]
        t1 = time.perf_counter()

        # clusters in bound order until max_rows; stop early once no later bound can beat the k-th best change
        out_ids, out_reg, out_d, out_f, out_t, out_c = [], [], [], [], [], []
        kth = -np.inf
        read = probed = 0
        s3_requests = s3_bytes = 0
        exact = False
        Qc = np.stack([c.vector for c in conditions]).astype(np.float32) if conditions else None
        with ThreadPoolExecutor(self.threads) as pool:
            i = 0
            while i < len(cand):
                if bound[cand[i]] <= kth:
                    exact = True
                    break
                if read >= max_rows:
                    break
                # a batch of clusters worth about 1/8 of the budget, read in parallel
                batch = []
                want = max(1, max_rows // 8)
                got = 0
                while i < len(cand) and got < want and read + got < max_rows:
                    batch.append(cand[i])
                    got += int(rows_c[cand[i]])
                    i += 1
                blocks = [
                    (
                        int(self.e_reg[e]),
                        int(self.e_first[e]),
                        int(self.e_count[e]),
                        None if rows is None else sel[int(self.e_reg[e])][e_lo[e] : e_lo[e] + e_rows[e]],
                    )
                    for c in batch
                    for e in range(self.start[c], self.start[c + 1])
                    if in_scope[self.e_reg[e]] and (rows is None or e_rows[e])
                ]
                need: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
                for r, first, count, pick in blocks:
                    name = self.regions[r]
                    if name not in self.cold:
                        continue
                    a, b = (np.array([first]), np.array([first + count])) if pick is None else (pick, pick + 1)
                    for what in (str(self.years[yf]), str(self.years[yt]), "ids"):
                        need.setdefault(f"{name}.{what}", []).append((a, b))
                got_s3 = self.fetch(need, lease)
                s3_requests += got_s3.get("requests", 0)
                s3_bytes += got_s3.get("bytes", 0)
                for res in pool.map(
                    lambda b: self._block(b, yf, yt, q, Qc, conditions, gained, line_from, line_to), blocks
                ):
                    if res is not None:
                        out_ids.append(res[0])
                        out_reg.append(res[1])
                        out_d.append(res[2])
                        out_f.append(res[3])
                        out_t.append(res[4])
                        out_c.append(res[5])
                read += got
                probed += len(batch)
                if out_d:
                    d = np.concatenate(out_d if not thing else (out_t if gained else out_f))
                    if len(d) >= top_cells:
                        kth = float(np.partition(d, len(d) - top_cells)[len(d) - top_cells])
            else:
                exact = True  # every cluster that could qualify was read
        t2 = time.perf_counter()
        if out_d:
            ids = np.concatenate(out_ids)
            regi = np.concatenate(out_reg)
            d = np.concatenate(out_d)
            sf, s_t = np.concatenate(out_f), np.concatenate(out_t)
            cond = np.concatenate(out_c)
        else:
            ids = np.zeros(0, np.uint64)
            regi = np.zeros(0, np.int64)
            d = sf = s_t = np.zeros(0, np.float32)
            cond = np.zeros((0, len(conditions)), np.float32)
        kept = len(d)
        key = (s_t if gained else sf) if thing else d
        k = np.lexsort((ids, -key))[:top_cells]
        stats = {
            "mode": "store",
            "regions": [self.regions[r] for r in reg],
            "clusters_probed": probed,
            "cells_scanned": read,
            "candidates": int(rows_c[cand].sum()),
            "capped": not exact,
            "joined": read,
            "below_line": kept,
            "kept": kept,
            "scan_ms": round((t1 - t0) * 1e3, 1),
            "join_ms": round((t2 - t1) * 1e3, 1),
            "processes": self.threads,
            "exact": exact,
            "rank": rank,
            "cold_regions": [self.regions[r] for r in reg if self.regions[r] in self.cold],
            "s3_requests": s3_requests,
            "s3_bytes": s3_bytes,
        }
        return ChangeResult(
            ids=ids[k],
            regions=[self.regions[int(r)] for r in regi[k].tolist()],
            change=d[k].astype(np.float32),
            score_from=sf[k].astype(np.float32),
            score_to=s_t[k].astype(np.float32),
            conditions=cond[k],
            stats=stats,
        )

    def _block(
        self,
        block: tuple[int, int, int, np.ndarray | None],
        yf: int,
        yt: int,
        q: np.ndarray,
        Qc: np.ndarray | None,
        conditions: tuple[Condition, ...],
        gained: bool,
        line_from: float,
        line_to: float,
    ) -> tuple[np.ndarray, ...] | None:
        """One (region, cluster) block: the rows past both lines and every condition, with their scores. With a
        scope, only the block's rows `pick` (sorted row numbers of the region) are read."""
        r, first, count, pick = block
        name = self.regions[r]
        at = slice(first, first + count) if pick is None else pick
        if pick is not None:
            count = len(pick)
        vf = decode(np.asarray(self.column(name, str(self.years[yf]))[at]))
        vt = decode(np.asarray(self.column(name, str(self.years[yt]))[at]))
        sf, st = vf @ q, vt @ q
        ok = (st >= line_to) & (sf < line_from) if gained else (sf >= line_from) & (st < line_to)
        cond = np.zeros((count, len(conditions)), np.float32)
        if Qc is not None:
            for j, c in enumerate(conditions):
                cond[:, j] = (vf if c.layer == "from" else vt) @ Qc[j]
                ok &= c.passes(cond[:, j])
        rows = np.flatnonzero(ok)
        if not len(rows):
            return None
        ids = np.asarray(self.column(name, "ids")[at])[rows]
        d = (st - sf if gained else sf - st)[rows]
        return ids, np.full(len(rows), r, np.int64), d, sf[rows], st[rows], cond[rows]
