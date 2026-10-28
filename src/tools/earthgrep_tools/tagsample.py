"""Cells to look at for cluster tagging, picked where the imagery router has sharp imagery.

Cluster tagging shows the vision model ~40 image chips per k-means cluster (65,536 at 40 m). A cluster spans many
regions, and the chips are only as good as the imagery there: 0.1-0.6 m orthophotos / NAIP, 2 m CBERS-4A in Brazil,
10 m Sentinel-2 everywhere else (docs/imagery.md). So, per cluster:

1. Each region gets the GSD of the sharpest configured source that covers it (sources.SOURCES; Sentinel-2 = 10 m).
2. If the cluster has at least `min_sharp` cells and `min_sharp_share` of its cells in regions at <= `sharp_gsd_m`,
   the sample comes from those regions only (all of them if they hold fewer than `per_cluster` cells, topped up from
   the rest); otherwise from every region. Within a group, cells are spread over regions in proportion to the
   cluster's cells there (largest remainder), then drawn uniformly at random inside each region's block.
3. Only the sampled cell ids are read: the index format (earthgrep_search.index, docs/ms2/index-build.md) puts, per
   region and cluster, n_c int8 vectors [n_c, 64] and then n_c uint64 ids, at the byte offset in {REGION}.offsets.

Run it where the build is on local disk (the search box), not over S3: it reads ~40 scattered 8-byte ids per cluster
and region. Output: one row per cell (cluster, region, cell_id, lon, lat, source, gsd_m), where `source` is the
router's first choice there; the router still falls back at chip time if that source has a hole.
"""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pyarrow as pa

from earthgrep.grid import unpack
from earthgrep_tools import sources

DIM = 64  # int8 bytes per vector (earthgrep.aef.DIM)


@dataclass(frozen=True)
class Shards:
    path: Path
    regions: tuple[str, ...]
    offsets: np.ndarray  # int64 [R, k] byte offset of each cluster's block
    counts: np.ndarray  # int64 [R, k] cells per cluster

    @property
    def k(self) -> int:
        return self.counts.shape[1]


def load_shards(path: Path) -> Shards:
    """manifest.json and every region's .offsets (the .bin files are read lazily)."""
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text())
    k = int(manifest["k"])
    regions = [r for r in manifest["regions"] if (path / f"{r}.bin").is_file() and not r.endswith("-NONE")]
    offsets = np.empty((len(regions), k), np.int64)
    counts = np.empty((len(regions), k), np.int64)
    for i, r in enumerate(regions):
        off = np.fromfile(path / f"{r}.offsets", dtype="<u8").reshape(-1, 2).astype(np.int64)
        if len(off) != k:
            raise ValueError(f"{r}.offsets lists {len(off)} clusters, expected {k}")
        offsets[i], counts[i] = off[:, 0], off[:, 1]
    return Shards(path, tuple(regions), offsets, counts)


def region_source(region: str, names: list[str]) -> tuple[str, float]:
    """(name, GSD) of the sharpest configured source that covers the region; the global one if none does."""
    here = {region, region.split("-")[0]}
    cands = [sources.SOURCES[n] for n in names]
    local = [s for s in cands if s.areas is not None and not here.isdisjoint(s.areas)]
    best = min(local or [s for s in cands if s.areas is None], key=lambda s: s.gsd_m)
    return best.name, best.gsd_m


def allocate(counts: np.ndarray, n: int) -> np.ndarray:
    """n draws spread over the entries in proportion to counts (largest remainder), never more than an entry has."""
    counts = np.asarray(counts, np.int64)
    total = int(counts.sum())
    if total <= n:
        return counts.copy()
    exact = counts * (n / total)
    q = np.minimum(np.floor(exact).astype(np.int64), counts)
    rest = n - int(q.sum())
    for i in np.argsort(-(exact - q), kind="stable"):
        if rest == 0:
            break
        if q[i] < counts[i]:
            q[i] += 1
            rest -= 1
    return q


def quotas(
    counts: np.ndarray,
    sharp: np.ndarray,
    per_cluster: int,
    min_sharp: int = 10,
    min_sharp_share: float = 0.05,
) -> np.ndarray:
    """Cells to draw per region for one cluster (counts [R], sharp [R] bool)."""
    total = int(counts.sum())
    n_sharp = int(counts[sharp].sum())
    if total == 0:
        return np.zeros_like(counts)
    if n_sharp < min_sharp or n_sharp < min_sharp_share * total:
        return allocate(counts, per_cluster)
    q = np.zeros_like(counts)
    q[sharp] = allocate(counts[sharp], per_cluster)
    left = per_cluster - int(q.sum())
    if left > 0:
        q[~sharp] = allocate(counts[~sharp], left)
    return q


@lru_cache(maxsize=1024)
def _bin(path: Path) -> np.memmap:
    return np.memmap(path, dtype="<u8", mode="r")


def read_ids(sh: Shards, region: int, cluster: int, idx: np.ndarray) -> np.ndarray:
    """Cell ids at positions idx of a cluster's block in one region's .bin (blocks are n x 72 bytes, so the ids
    start on an 8-byte boundary)."""
    n = int(sh.counts[region, cluster])
    start = int(sh.offsets[region, cluster]) + n * DIM
    mm = _bin(sh.path / f"{sh.regions[region]}.bin")
    return np.asarray(mm[start // 8 + np.asarray(idx, np.int64)], dtype=np.uint64)


def centres(ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(lon, lat) of each cell centre (earthgrep.grid.unpack; one pyproj transform per UTM zone)."""
    from pyproj import Transformer

    cells = [unpack(int(i)) for i in ids]
    xy = np.array([c.centre_xy() for c in cells], dtype=float).reshape(-1, 2)
    epsg = np.array([c.epsg for c in cells], dtype=np.int64)
    lon, lat = np.empty(len(cells)), np.empty(len(cells))
    for e in np.unique(epsg).tolist():
        sel = epsg == e
        lon[sel], lat[sel] = Transformer.from_crs(e, 4326, always_xy=True).transform(xy[sel, 0], xy[sel, 1])
    return lon, lat


def sample(
    path: Path,
    names: list[str],
    per_cluster: int = 40,
    sharp_gsd_m: float = 2.0,
    seed: int = 0,
    clusters: list[int] | None = None,
) -> pa.Table:
    """The tagging sample of a build directory as an Arrow table, one row per cell."""
    sh = load_shards(path)
    chosen = [region_source(r, names) for r in sh.regions]
    sharp = np.array([g <= sharp_gsd_m for _, g in chosen])
    rng = np.random.default_rng(seed)
    rows: dict[str, list] = {"cluster": [], "region": [], "cell_id": [], "source": [], "gsd_m": []}
    for c in clusters if clusters is not None else range(sh.k):
        q = quotas(sh.counts[:, c], sharp, per_cluster)
        for r in np.flatnonzero(q).tolist():
            idx = np.sort(rng.choice(int(sh.counts[r, c]), size=int(q[r]), replace=False))
            ids = read_ids(sh, r, c, idx)
            m = len(ids)
            rows["cluster"] += [c] * m
            rows["region"] += [sh.regions[r]] * m
            rows["cell_id"] += ids.tolist()
            rows["source"] += [chosen[r][0]] * m
            rows["gsd_m"] += [chosen[r][1]] * m
    ids = np.array(rows["cell_id"], dtype=np.uint64)
    lon, lat = centres(ids)
    return pa.table(
        {
            "cluster": pa.array(rows["cluster"], pa.uint32()),
            "region": pa.array(rows["region"], pa.string()),
            "cell_id": pa.array(ids, pa.uint64()),
            "lon": pa.array(lon, pa.float64()),
            "lat": pa.array(lat, pa.float64()),
            "source": pa.array(rows["source"], pa.string()),
            "gsd_m": pa.array(rows["gsd_m"], pa.float32()),
        }
    )
