"""Read the 40 m cluster-index shards on the research VM's disk as place-ordered arrays (plan §4,
docs/multiyear-new-england.md).

Shard format (src/index/earthgrep_index/clusters/shard.py; the manifest's "format" says the same): <REGION>.bin holds,
for each cluster c = 0..k-1 in order, int8 vectors [n_c, 64] followed by uint64 cell ids [n_c], little-endian;
<REGION>.offsets is uint64 [k, 2] = (byte offset of cluster c's block, n_c). Every cell of the region is in its file,
only ordered by cluster. Each year has its own k-means, so rows and clusters differ between years, but the cell ids
are the same (infra/aws/research/AGENTS.md), so years join by id. This reader is a few lines on purpose: importing
earthgrep_index would pull faiss, gcsfs and the ingest package onto the VM.
"""

import json
import os
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM

ROW_BYTES = DIM + 8  # int8 vector + uint64 id
NE = ("US-ME", "US-NH", "US-VT", "US-MA", "US-RI", "US-CT")
SEED_REGIONS = ("US-NY", "US-NJ", "US-PA")  # held-out seeds come from here (plan §6.2)
YEARS = tuple(range(2017, 2026))
INDEX = Path(os.environ.get("EG_INDEX", "/data/index"))  # eg-fetch's destination on the research VM
WORK = Path(os.environ.get("EG_WORK", "/data/work/multiyear-ne"))


def build_dir(year: int, level_m: int = 40, index: Path | None = None) -> Path:
    """The newest finished build (one with manifest.json) of l<level>-<year>, as eg-fetch and the search box pick."""
    root = (index or INDEX) / f"l{level_m}-{year}"
    builds = sorted(d for d in root.iterdir() if (d / "manifest.json").exists()) if root.is_dir() else []
    if not builds:
        raise FileNotFoundError(f"no finished build under {root} (run eg-fetch)")
    return builds[-1]


def manifest(year: int, level_m: int = 40, index: Path | None = None) -> dict:
    return json.loads((build_dir(year, level_m, index) / "manifest.json").read_text())


class Shard:
    """One region of one year: memory-mapped .bin plus its offsets."""

    def __init__(self, year: int, region: str, level_m: int = 40, index: Path | None = None) -> None:
        d = build_dir(year, level_m, index)
        self.path = d / f"{region}.bin"
        self.offsets = np.fromfile(d / f"{region}.offsets", dtype="<u8").reshape(-1, 2).astype(np.int64)
        self.raw = np.memmap(self.path, dtype=np.uint8, mode="r")
        self.blocks = self.offsets[self.offsets[:, 1] > 0]
        self.n = int(self.blocks[:, 1].sum())

    def ids(self) -> np.ndarray:
        """Cell ids in file order (uint64 [n])."""
        out = np.empty(self.n, dtype=np.uint64)
        pos = 0
        for off, n in self.blocks:
            out[pos : pos + n] = self.raw[off + n * DIM : off + n * ROW_BYTES].view("<u8")
            pos += n
        return out

    def vectors(self) -> np.ndarray:
        """int8 vectors in file order ([n, 64])."""
        out = np.empty((self.n, DIM), dtype=np.int8)
        pos = 0
        for off, n in self.blocks:
            out[pos : pos + n] = self.raw[off : off + n * DIM].view(np.int8).reshape(n, DIM)
            pos += n
        return out

    def sorted(self) -> tuple[np.ndarray, np.ndarray]:
        """(ids uint64 [n], int8 vectors [n, 64]), sorted by cell id: the place order every year shares."""
        ids = self.ids()
        order = np.argsort(ids, kind="stable")
        return ids[order], self.vectors()[order]

    def gather(self, wanted: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(ids, int8 vectors) of the cells in `wanted` that this region holds, sorted by id; reads block by block."""
        wanted = np.unique(wanted.astype(np.uint64))
        got_ids, got_vecs = [], []
        for off, n in self.blocks:
            ids = self.raw[off + n * DIM : off + n * ROW_BYTES].view("<u8")
            hit = np.isin(ids, wanted, assume_unique=True)
            if hit.any():
                got_ids.append(ids[hit])
                got_vecs.append(self.raw[off : off + n * DIM].view(np.int8).reshape(n, DIM)[hit])
        if not got_ids:
            return np.empty(0, np.uint64), np.empty((0, DIM), np.int8)
        ids, vecs = np.concatenate(got_ids), np.concatenate(got_vecs)
        order = np.argsort(ids)
        return ids[order], vecs[order]
