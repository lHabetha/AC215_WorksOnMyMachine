"""Random New England cells by how much their vector changed between two years, for looking at them on NAIP.

    uv run python -m multiyear_ne.sample_pairs [--a 2021 --b 2023] [--per-band 12]

Default years 2021 and 2023: both have a NAIP campaign in all six states (docs/multiyear-new-england.md §5.1), so each
cell can be shown in a photo of the same two years. Bands are cosine ranges; cells are drawn uniformly from all
cells in a band (so the mix of land cover is the band's own). Writes $EG_WORK/pairs-<A>-<B>-<run_id>.json with each
cell's id, state, centre (lon, lat) and cosine, and the share of all cells in every band.
"""

import argparse
import json

import numpy as np
from pyproj import Transformer

from earthgrep.grid import unpack
from earthgrep.runlog import get_logger, run
from multiyear_ne.drift import cosines
from multiyear_ne.layers import NE, WORK, Shard

log = get_logger("multiyear-ne")
BANDS = ((0.99, 1.01), (0.975, 0.985), (0.945, 0.955), (0.90, 0.92), (-1.0, 0.80))


def centre_lonlat(cell_id: int) -> tuple[float, float]:
    c = unpack(int(cell_id))
    x, y = c.centre_xy()
    lon, lat = Transformer.from_crs(c.epsg, 4326, always_xy=True).transform(x, y)
    return float(lon), float(lat)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--a", type=int, default=2021)
    p.add_argument("--b", type=int, default=2023)
    p.add_argument("--per-band", type=int, default=12)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    rng = np.random.default_rng(args.seed)
    with run() as run_id:
        cos, ids, state = [], [], []
        for region in NE:
            ia, va = Shard(args.a, region).sorted()
            ib, vb = Shard(args.b, region).sorted()
            if not np.array_equal(ia, ib):
                raise SystemExit(f"{region}: cell ids differ between {args.a} and {args.b}")
            cos.append(cosines(va, vb))
            ids.append(ia)
            state.append(np.full(len(ia), NE.index(region), dtype=np.int8))
            log.info("pair cosines", extra={"region": region, "cells": len(ia)})
        c, i, s = np.concatenate(cos), np.concatenate(ids), np.concatenate(state)
        out = {"run_id": run_id, "a": args.a, "b": args.b, "cells": len(c), "bands": []}
        for lo, hi in BANDS:
            inside = np.flatnonzero((c >= lo) & (c < hi))
            pick = rng.choice(inside, size=min(args.per_band, len(inside)), replace=False)
            out["bands"].append(
                {
                    "lo": lo,
                    "hi": hi,
                    "share": float(len(inside) / len(c)),
                    "cells": [
                        {
                            "id": int(i[k]),
                            "state": NE[s[k]],
                            "cos": float(c[k]),
                            "lonlat": centre_lonlat(i[k]),
                        }
                        for k in sorted(pick, key=lambda k: -c[k])
                    ],
                }
            )
        path = WORK / f"pairs-{args.a}-{args.b}-{run_id}.json"
        path.write_text(json.dumps(out, indent=1))
        print(path)


if __name__ == "__main__":
    main()
