"""Step 1: stratified training sample of 10 m cells from all CONUS tiles.

    python -m c10.sample --n 100000000 --blocks 16 --sub 25000000 --threads 128

Deviation from the plan's "~32 windows of 128x128 per tile": the COGs store 1024x1024 blocks, one per band
(earthgrep.aef.read_window), so a 128x128 window costs the same 64 block reads as a whole 1024x1024 block. Each tile
therefore contributes `--blocks` random whole blocks (chosen without replacement, weighted by the block's valid
share from the l320 layer, so fully masked blocks are not read), and its quota is drawn uniformly from the valid cells
of those blocks. Quota of a tile = n x (its valid cells / all valid cells), valid cells counted on the l320 layer
(one l320 cell = 32x32 cells at 10 m). Output (DATA/sample): sample-int8.npy (n, 64) int8, sample-ids.npy (n, 3)
uint16 (tile number in the CONUS list, row, col at 10 m; rows as stored = south-up), sub-<m>.npy (indices of the
random sub-sample), tiles.json (tile ids, quotas, blocks read, valid cells drawn from).
"""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

from c10.common import BLOCK, DATA, log, write_json
from c10.probe import read_block

MASKED = -128


def quotas(valid: np.ndarray, n: int) -> np.ndarray:
    """Largest-remainder apportionment of n over tiles by valid-cell count (sums to n exactly)."""
    share = valid / valid.sum() * n
    q = np.floor(share).astype(np.int64)
    rest = n - int(q.sum())
    q[np.argsort(-(share - q), kind="stable")[:rest]] += 1
    return q


def pick_blocks(block_valid: np.ndarray, b: int, rng: np.random.Generator) -> list[tuple[int, int]]:
    """Up to b distinct blocks (row, col) of an 8x8 grid, weighted by their valid share; empty blocks never."""
    flat = block_valid.ravel().astype(np.float64)
    nz = np.flatnonzero(flat > 0)
    if len(nz) == 0:
        return []
    take = rng.choice(nz, size=min(b, len(nz)), replace=False, p=flat[nz] / flat[nz].sum())
    return [(int(i) // 8, int(i) % 8) for i in sorted(take)]


def reduce_block(br: int, bc: int, arr: np.ndarray, quota: int, rng: np.random.Generator) -> tuple:
    """A block's valid-cell count and a uniform random subset of at most `quota` of its valid cells (in random
    order): no tile ever needs more than `quota` cells from one block, so the rest need not stay in memory."""
    v = arr.reshape(64, -1).T
    ok = np.flatnonzero(v[:, 0] != MASKED)
    keep = rng.permutation(ok)[:quota]
    r, c = np.divmod(keep, BLOCK)
    return len(ok), np.ascontiguousarray(v[keep]), np.stack([r + br * BLOCK, c + bc * BLOCK], 1).astype(np.uint16)


def draw(blocks: list[tuple], quota: int, rng: np.random.Generator) -> tuple:
    """Uniform draw of `quota` valid cells (without replacement) from the union of the blocks' valid cells:
    per-block counts from a multivariate hypergeometric draw, then the first count cells of each block's random
    subset. Returns (int8 (m, 64), uint16 (m, 2) row/col, valid cells in the blocks)."""
    counts = np.array([b[0] for b in blocks], np.int64)
    pool = int(counts.sum())
    if pool == 0:
        return np.empty((0, 64), np.int8), np.empty((0, 2), np.uint16), 0
    take = rng.multivariate_hypergeometric(counts, min(quota, pool))
    vec = np.concatenate([b[1][:t] for b, t in zip(blocks, take, strict=True)])
    rc = np.concatenate([b[2][:t] for b, t in zip(blocks, take, strict=True)])
    return vec, rc, pool


def block_validity(l320_dir: Path, tile_id: str) -> np.ndarray:
    """(8, 8) valid share per 10 m block from the l320 tile (256x256 cells, same row order as the COG)."""
    meta = json.loads(next(l320_dir.glob(f"*/{tile_id}.json")).read_text())
    arr = np.load(next(l320_dir.glob(f"*/{tile_id}.npy")), mmap_mode="r")
    ok = arr[..., 0] != MASKED  # (256, 256)
    h, w = meta["height"], meta["width"]
    return ok.reshape(8, h // 8, 8, w // 8).mean(axis=(1, 3))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=100_000_000)
    p.add_argument("--sub", type=int, default=25_000_000)
    p.add_argument("--blocks", type=int, default=32)
    p.add_argument("--threads", type=int, default=128)
    p.add_argument("--l320", type=Path, default=Path("/mnt/data/layers/2024/l320"))
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    from c10.common import conus_tiles

    out = DATA / "sample"
    parts = out / "parts"
    parts.mkdir(parents=True, exist_ok=True)
    tiles = conus_tiles()
    validity = [block_validity(args.l320, t.tile_id) for t in tiles]
    valid = np.array([v.sum() for v in validity])  # proportional to valid cells (64 blocks x share)
    q = quotas(valid, args.n)
    log("plan", tiles=len(tiles), n=args.n, blocks=args.blocks, zero_valid_tiles=int((valid == 0).sum()))

    def one(i: int) -> dict:
        part = parts / f"{i:04d}.npz"
        if part.exists():
            z = np.load(part)
            return {"i": i, "drawn": len(z["vec"]), "pool": int(z["pool"]), "blocks": int(z["blocks"]), "s": 0.0}
        rng = np.random.default_rng([args.seed, i])
        chosen = pick_blocks(validity[i], args.blocks, rng)
        t0 = time.time()
        blocks = []
        for br, bc in chosen:
            for attempt in range(4):
                try:
                    blocks.append(reduce_block(br, bc, read_block(tiles[i].url, br, bc), int(q[i]), rng))
                    break
                except Exception as e:  # rasterio/GDAL raise several types on a flaky range read
                    if attempt == 3:
                        raise
                    log("retry", tile=tiles[i].tile_id, block=[br, bc], error=repr(e)[:200])
                    time.sleep(5 * (attempt + 1))
        vec, rc, pool = draw(blocks, int(q[i]), rng)
        tmp = part.with_suffix(".tmp.npz")
        np.savez(tmp, vec=vec, rc=rc, pool=pool, blocks=len(chosen))
        tmp.replace(part)
        return {"i": i, "drawn": len(vec), "pool": pool, "blocks": len(chosen), "s": time.time() - t0}

    t0, done, rows = time.time(), 0, []
    with ThreadPoolExecutor(args.threads) as ex:
        futs = [ex.submit(one, i) for i in range(len(tiles))]
        for f in as_completed(futs):
            rows.append(f.result())
            done += 1
            if done % 50 == 0:
                log("progress", done=done, of=len(tiles), s=round(time.time() - t0))
    read_s = time.time() - t0
    rows.sort(key=lambda r: r["i"])
    n = sum(r["drawn"] for r in rows)
    vec = np.lib.format.open_memmap(out / "sample-int8.npy", mode="w+", dtype=np.int8, shape=(n, 64))
    ids = np.lib.format.open_memmap(out / "sample-ids.npy", mode="w+", dtype=np.uint16, shape=(n, 3))
    pos = 0
    for r in rows:
        z = np.load(parts / f"{r['i']:04d}.npz")
        m = len(z["vec"])
        vec[pos : pos + m], ids[pos : pos + m, 0], ids[pos : pos + m, 1:] = z["vec"], r["i"], z["rc"]
        pos += m
    vec.flush()
    ids.flush()
    sub = np.sort(np.random.default_rng(args.seed + 1).choice(n, size=min(args.sub, n), replace=False))
    np.save(out / f"sub-{args.sub}.npy", sub)
    blocks_read = sum(r["blocks"] for r in rows)
    write_json(
        out / "tiles.json",
        {
            "tile_ids": [t.tile_id for t in tiles],
            "quota": q.tolist(),
            "drawn": [r["drawn"] for r in rows],
            "blocks_read": [r["blocks"] for r in rows],
            "valid_cells_in_blocks": [r["pool"] for r in rows],
        },
    )
    res = {
        "n": n,
        "n_target": args.n,
        "shortfall_tiles": int(sum(r["drawn"] < q[r["i"]] for r in rows)),
        "sub": len(sub),
        "blocks_per_tile_target": args.blocks,
        "blocks_read": blocks_read,
        "tiles_with_blocks": int(sum(r["blocks"] > 0 for r in rows)),
        "read_s": round(read_s, 1),
        "blocks_per_s": round(blocks_read / read_s, 2),
        "cells_read_per_s": round(blocks_read * BLOCK * BLOCK / read_s),
    }
    write_json(out / "sample.json", res)
    log("done", **res)


if __name__ == "__main__":
    main()
