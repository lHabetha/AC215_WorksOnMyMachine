"""Pick and load the search backend for one year and level."""

from collections.abc import Collection
from pathlib import Path
from typing import Literal

import numpy as np

from earthgrep.config import Settings
from earthgrep_index.ann import FaissIndex, slug
from earthgrep_index.exact import ExactIndex
from earthgrep_index.layerview import Hits, LayerView

BackendKind = Literal["auto", "exact", "faiss"]


class Backend:
    """Exact or FAISS search plus result conversion; what the service and the benchmark use."""

    def __init__(self, layer: LayerView, index: ExactIndex | FaissIndex) -> None:
        self.layer, self.index = layer, index

    @property
    def exact(self) -> bool:
        return self.index.exact

    def search(self, q: np.ndarray, k: int, tile_nos: Collection[int] | None = None) -> Hits:
        """tile_nos: restrict to the cells of these tiles (a region)."""
        return self.index.search(q, k, tile_nos)


def index_root(settings: Settings, year: int, level_m: int) -> Path:
    return settings.data_dir / "index" / str(year) / f"l{level_m}"


def index_dir(settings: Settings, year: int, level_m: int, factory: str) -> Path:
    return index_root(settings, year, level_m) / slug(factory)


def load(
    settings: Settings,
    year: int,
    level_m: int,
    kind: BackendKind | None = None,
    factory: str | None = None,
    nprobe: int | None = None,
    rerank: int | None = None,
) -> Backend:
    """auto: FAISS if an index for this factory exists, else exact. Unset arguments come from settings."""
    kind = kind or settings.index_backend
    factory = factory or settings.index_factory
    nprobe = settings.index_nprobe if nprobe is None else nprobe
    rerank = settings.index_rerank if rerank is None else rerank
    layer = LayerView(settings.layer_dir(year, level_m))
    d = index_dir(settings, year, level_m, factory)
    if kind == "faiss" or (kind == "auto" and (d / "manifest.json").exists()):
        return Backend(layer, FaissIndex(layer, d, nprobe=nprobe, rerank=rerank, mmap=settings.index_mmap))
    return Backend(layer, ExactIndex(layer))
