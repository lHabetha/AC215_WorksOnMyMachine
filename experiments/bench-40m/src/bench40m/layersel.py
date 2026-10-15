"""Which tiles of a layer a run uses: all, the first N (--limit), or named ones (--tiles).

    python -m bench40m.layersel --seeds seeds/seeds-v2.json --level 20 [--n 3]   # tiles holding the most seeds

--limit N suits synthetic or regional layers. On the full CONUS layer the first tiles in layer order hold no seed, so
a smoke run of the query pipeline (exact -> simulate -> sweep / fsweep) passes the same --tiles to every step; the
runs check each other's tile ids, so a mismatch fails loudly.
"""

import argparse
import hashlib
from collections import Counter
from pathlib import Path

import numpy as np

from earthgrep.config import Settings
from earthgrep_index.layerview import LayerView, split_ids


def add_args(p: argparse.ArgumentParser) -> None:
    g = p.add_mutually_exclusive_group()
    g.add_argument("--limit", type=int, help="only the first N tiles in layer order (smoke runs)")
    g.add_argument("--tiles", nargs="+", help="only these tile ids (smoke runs on real data: see bench40m.layersel)")


def open_layer(layer_dir: Path, limit: int | None = None, tiles: list[str] | None = None) -> LayerView:
    if limit and tiles:
        raise ValueError("give either limit or tiles")
    layer = LayerView(layer_dir)
    if limit:
        return LayerView(layer_dir, tile_ids=layer.tile_ids[:limit])
    if tiles:
        unknown = sorted(set(tiles) - set(layer.tile_ids))
        if unknown:
            raise ValueError(f"tiles not in {layer_dir}: {unknown}")
        return LayerView(layer_dir, tile_ids=tiles)
    return layer


def subset_tag(limit: int | None, tiles: list[str] | None) -> str | None:
    """Name of a tile subset for work directories, so a smoke run never shares one with a full-layer run."""
    if limit:
        return f"limit{limit}"
    if tiles:
        return "tiles-" + hashlib.sha256(" ".join(sorted(tiles)).encode()).hexdigest()[:8]
    return None


def seed_tiles(layer: LayerView, seeds: dict, n: int) -> list[str]:
    """The n tiles holding the most seed points (ties in layer order); seeds outside the layer are skipped."""
    counts: Counter[int] = Counter()
    for s in seeds["seeds"]:
        try:
            cell = layer.locate(s["lat"], s["lon"])
        except ValueError:
            continue
        tile, _ = split_ids(np.array([cell]))
        counts[int(tile[0])] += 1
    ranked = sorted(counts, key=lambda t: (-counts[t], t))
    return [layer.tile_ids[t] for t in ranked[:n]]


def main() -> None:
    from bench40m.seeds import load_seeds

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--level", type=int, required=True)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--n", type=int, default=3)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    args = p.parse_args()
    layer = LayerView(args.data_dir / "layers" / str(args.year) / f"l{args.level}")
    print(" ".join(seed_tiles(layer, load_seeds(args.seeds), args.n)))


if __name__ == "__main__":
    main()
