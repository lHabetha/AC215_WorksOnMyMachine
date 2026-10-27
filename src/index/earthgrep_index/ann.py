"""FAISS IVF index over a layer, one index per UTM zone (docs/decisions.md D3).

Layout: {data_dir}/index/{year}/l{level}/{name}/{zone}.faiss + manifest.json, where name is a slug of the FAISS
factory string (e.g. "IVF4096,PQ16" -> ivf4096-pq16). Metric is inner product: AEF vectors are unit length, so
this is cosine similarity. Ids stored in FAISS are internal ids (earthgrep_index.layerview).

Search: query every zone index with nprobe lists, merge, and optionally re-rank the best rerank * k candidates
with exact scores from the layer on disk (PQ codes are lossy; re-ranking a few thousand vectors costs milliseconds).
A region search (tile_nos) queries only the zones holding those tiles and lets FAISS skip every other cell while it
scans the lists (an ID selector over the tiles' id ranges; feasibility test 13).
"""

import json
import re
import time
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import faiss
import numpy as np

from earthgrep.runlog import get_logger
from earthgrep_index.layerview import Hits, LayerView, dequantise_rows, internal_ids, tile_id_range, top_k

log = get_logger("index")
TRAIN_PER_LIST = 40  # FAISS warns below 39 training points per list
MAX_TRAIN = 2_000_000
HNSW_EF_SEARCH = 128  # floor for the coarse quantizer's search breadth (see FaissIndex.search)
KMEANS_NITER = 10  # FAISS default 25; coarse k-means converges early on unit vectors (benchmark it)


def slug(factory: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", factory.lower()).strip("-")


def auto_nlist(n: int) -> int:
    """~4 * sqrt(n), as a power of two in [16, 65536] (FAISS guideline: 4..16 * sqrt(n))."""
    return int(min(65536, max(16, 2 ** round(np.log2(4 * np.sqrt(max(n, 1)))))))


def resolve_factory(factory: str, n: int) -> str:
    """'IVF{nlist},PQ16' -> 'IVF4096,PQ16' using auto_nlist for this zone."""
    return factory.replace("{nlist}", str(auto_nlist(n)))


def build(
    layer: LayerView, out_dir: Path, factory: str = "IVF16384_HNSW32,PQ32", seed: int = 0, niter: int = KMEANS_NITER
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    zones = sorted({t.zone for t in layer.tiles})
    rng = np.random.default_rng(seed)
    manifest: dict = {
        "factory": factory,
        "niter": niter,
        "level_m": layer.level_m,
        "tile_ids": layer.tile_ids,
        "zones": {},
    }
    t_all = time.time()
    for zone in zones:
        t0 = time.time()
        tile_nos = [i for i, t in enumerate(layer.tiles) if t.zone == zone]
        n = sum(layer.tiles[i].valid_cells for i in tile_nos)
        if n == 0:
            continue
        fac = resolve_factory(factory, n)
        index = faiss.index_factory(64, fac, faiss.METRIC_INNER_PRODUCT)
        ivf = faiss.extract_index_ivf(index)
        ivf.cp.niter = niter
        concrete = faiss.downcast_index(ivf)
        if isinstance(concrete, faiss.IndexIVFPQ):
            # The factory enables it for PQ; it only helps Hamming-distance search, which we do not use, and it
            # dominated training time (6 s of 6.1 s on 2k vectors, measured 10 Oct 2026).
            # SWIG property: exists at runtime, missing from the type stubs.
            concrete.do_polysemous_training = False  # ty: ignore[unresolved-attribute]
        n_train = min(MAX_TRAIN, n, TRAIN_PER_LIST * ivf.nlist)
        sample = []
        for i in tile_nos:
            valid = layer.valid_offsets(i)
            take = rng.choice(valid, size=min(len(valid), int(np.ceil(n_train * len(valid) / n))), replace=False)
            sample.append(dequantise_rows(layer.vectors(i)[np.sort(take)]))
        index.train(np.concatenate(sample)[:n_train])
        t_train = time.time() - t0
        for i in tile_nos:
            valid = layer.valid_offsets(i)
            index.add_with_ids(dequantise_rows(layer.vectors(i)[valid]), internal_ids(i, valid))
        path = out_dir / f"{zone}.faiss"
        faiss.write_index(index, str(path))
        manifest["zones"][zone] = {
            "factory": fac,
            "n": int(index.ntotal),
            "bytes": path.stat().st_size,
            "train_seconds": round(t_train, 2),
            "seconds": round(time.time() - t0, 2),
        }
        log.info("zone built", extra={"zone": zone} | manifest["zones"][zone])
    manifest["seconds"] = round(time.time() - t_all, 2)
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def region_selector(tile_nos: Collection[int]) -> tuple[faiss.IDSelector, list]:
    """FAISS selector accepting the cells of these tiles: one id range per run of consecutive tile numbers, OR-ed.
    Returns (selector, keep-alive list): SWIG selectors do not own their children, so the caller must hold the list."""
    runs: list[list[int]] = []
    for t in sorted(set(tile_nos)):
        if runs and t == runs[-1][1]:
            runs[-1][1] = t + 1
        else:
            runs.append([t, t + 1])
    parts: list = [faiss.IDSelectorRange(tile_id_range(a)[0], tile_id_range(b - 1)[1]) for a, b in runs]
    keep = list(parts)
    sel = parts[0]
    for part in parts[1:]:
        sel = faiss.IDSelectorOr(sel, part)
        keep.append(sel)
    return sel, keep


class FaissIndex:
    exact = False

    def __init__(
        self, layer: LayerView, index_dir: Path, nprobe: int = 32, rerank: int = 10, mmap: bool = False
    ) -> None:
        """mmap=True memory-maps the inverted lists instead of reading them: a query only touches the lists it
        probes, so RAM no longer has to hold the whole index (the OS page cache keeps the hot lists)."""
        manifest = json.loads((index_dir / "manifest.json").read_text())
        if manifest["tile_ids"] != layer.tile_ids:
            raise ValueError(f"{index_dir} was built for a different set of tiles; rebuild it")
        self.layer, self.manifest = layer, manifest
        flag = faiss.IO_FLAG_MMAP if mmap else 0
        self.indexes = {z: faiss.read_index(str(index_dir / f"{z}.faiss"), flag) for z in manifest["zones"]}
        self.nprobe, self.rerank = nprobe, rerank
        self._zone_of = [t.zone for t in layer.tiles]
        self._pool = ThreadPoolExecutor(max_workers=max(1, len(self.indexes)))

    @property
    def bytes(self) -> int:
        return sum(z["bytes"] for z in self.manifest["zones"].values())

    def _search_zone(
        self, index: faiss.Index, q: np.ndarray, fetch: int, tile_nos: list[int] | None = None
    ) -> tuple[np.ndarray, np.ndarray]:
        ivf = faiss.extract_index_ivf(index)
        ivf.nprobe = self.nprobe
        quantizer = faiss.downcast_index(ivf.quantizer)
        if isinstance(quantizer, faiss.IndexHNSW):
            # The HNSW default efSearch=16 caps how well the nprobe lists are found: on California l80,
            # prototype recall@100 stopped at 0.79 for any nprobe, and reached 0.94-0.996 with 128 (test 7).
            quantizer.hnsw.efSearch = max(HNSW_EF_SEARCH, self.nprobe)
        if tile_nos is None:
            d, i = index.search(q, fetch)
        else:
            sel, _keep = region_selector(tile_nos)
            params = faiss.SearchParametersIVF()
            params.sel, params.nprobe = sel, self.nprobe
            d, i = index.search(q, fetch, params=params)
        ok = i[0] >= 0
        return i[0][ok], d[0][ok]

    def search(self, q: np.ndarray, k: int, tile_nos: Collection[int] | None = None) -> Hits:
        """tile_nos: restrict the search to the cells of these tiles (a region)."""
        q = np.asarray(q, np.float32).reshape(1, -1)
        fetch = k * max(self.rerank, 1)
        if tile_nos is None:
            jobs = [(index, None) for index in self.indexes.values()]
        else:
            by_zone: dict[str, list[int]] = {}
            for t in tile_nos:
                by_zone.setdefault(self._zone_of[t], []).append(int(t))
            jobs = [(self.indexes[z], ts) for z, ts in by_zone.items()]
        # One query is single-threaded inside FAISS, so zones run in parallel threads (FAISS releases the GIL).
        parts = list(self._pool.map(lambda job: self._search_zone(job[0], q, fetch, job[1]), jobs))
        hits = top_k(np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts]), fetch)
        if self.rerank:
            hits = top_k(hits.ids, self.layer.exact_scores(q[0], hits.ids).astype(np.float32), k)
        return Hits(hits.ids[:k], hits.scores[:k])
