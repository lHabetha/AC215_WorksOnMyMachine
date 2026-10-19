"""Atlas P1: fixed splits of the 178 subset tiles.

    python -m c10.atlassplits

- MAIN: tiles grouped into N_BLOCKS spatial blocks (k-means on tile centres, seed SEED); blocks are assigned to
  train / val / test (60 / 20 / 20 by tile count) separately inside each of BANDS longitude bands across CONUS, so
  every region contributes to every split. Never a random cell split (neighbouring cells are near-duplicates).
- TRANSFER: east (tile centre east of -100 deg) vs west.
- Concept folds for zero-shot are assigned with the concept list (c10.atlasconcepts), not here.
Output DATA/labels/splits.json (per tile: id, centre, block, band, split, side), uploaded.
"""


import numpy as np
from pyproj import Transformer
from scipy.cluster.vq import kmeans2

from c10.common import DATA, log, upload, write_json
from c10.st import layer

N_BLOCKS = 30
BANDS = 5
SEED = 20261017
SHARES = (("train", 0.6), ("val", 0.2), ("test", 0.2))


def main() -> None:
    lay = layer(40)
    cen = []
    for m in lay.tiles:
        a, _, x0, _, e, y0 = m.transform
        x, y = x0 + a * m.width / 2, y0 + e * m.height / 2
        lon, lat = Transformer.from_crs(m.epsg, 4326, always_xy=True).transform(x, y)
        cen.append((lon, lat))
    cen = np.array(cen)
    rng = np.random.default_rng(SEED)
    _, block = kmeans2(cen, N_BLOCKS, seed=rng, minit="++")
    band_edges = np.quantile(cen[:, 0], np.linspace(0, 1, BANDS + 1))
    band = np.clip(np.searchsorted(band_edges, cen[:, 0], side="right") - 1, 0, BANDS - 1)
    split = np.empty(len(cen), object)
    for b in range(BANDS):
        blocks = np.unique(block[band == b])
        # a block straddling two bands goes with the band holding most of its tiles
        blocks = [k for k in blocks if np.bincount(band[block == k], minlength=BANDS).argmax() == b]
        rng.shuffle(blocks)
        sizes = np.array([(block == k).sum() for k in blocks])
        cum = np.cumsum(sizes) / max(1, sizes.sum())
        for k, c in zip(blocks, cum, strict=True):
            split[block == k] = "train" if c <= 0.6 + 1e-9 else ("val" if c <= 0.8 + 1e-9 else "test")
    # guard: every split non-empty (tiny bands can put all their blocks in one split)
    for name, _ in SHARES:
        if not (split == name).any():
            raise ValueError(f"split {name} empty")
    side = np.where(cen[:, 0] > -100, "east", "west")
    tiles = [{"tile": t, "lon": round(float(cen[i, 0]), 4), "lat": round(float(cen[i, 1]), 4), "block": int(block[i]),
              "band": int(band[i]), "split": str(split[i]), "side": str(side[i])} for i, t in enumerate(lay.tile_ids)]
    counts = {name: int((split == name).sum()) for name, _ in SHARES}
    out = DATA / "labels" / "splits.json"
    write_json(out, {"seed": SEED, "blocks": N_BLOCKS, "bands": BANDS, "counts": counts,
                     "east_west": {s: int((side == s).sum()) for s in ("east", "west")}, "tiles": tiles})
    upload(out, "labels/splits.json")
    log("done", **counts)


if __name__ == "__main__":
    main()
