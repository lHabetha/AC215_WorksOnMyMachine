"""Synthetic layers for offline tests (no network, no real data): tiles in the earthgrep.layers format with random
unit vectors around a few cluster centres, some masked cells, and grid-aligned origins in two UTM zones. Also a
throwaway postgres:16 for migration and chat store tests (`postgres_server`, `fresh_database`)."""

import contextlib
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Generator
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM, MASKED, quantise
from earthgrep.layers import TileMeta, write_tile

# (zone, epsg, x0, y0, south_up): aligned with the grid at every level up to 640 m (see earthgrep.grid). One tile is
# north-up (origin at its north-west corner) and one south-up (origin at its south-west corner, as AEF stores them),
# so tests exercise both orientations.
TILE_ORIGINS = [("10N", 32610, 600_160.0, 3_920_000.0, False), ("11N", 32611, 400_160.0, 3_920_000.0, True)]


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def make_layer(
    layer_dir: Path, level_m: int = 80, size: int = 48, n_clusters: int = 5, masked_frac: float = 0.1, seed: int = 0
) -> np.ndarray:
    """Write one size x size tile per entry of TILE_ORIGINS. Returns the cluster centres (n_clusters, 64)."""
    rng = np.random.default_rng(seed)
    centres = unit(rng.normal(size=(n_clusters, DIM)))
    for no, (zone, epsg, x0, y0, south_up) in enumerate(TILE_ORIGINS):
        labels = rng.integers(n_clusters, size=size * size)
        vecs = unit(centres[labels] + 0.15 * rng.normal(size=(size * size, DIM)))
        data = quantise(vecs)
        masked = rng.random(size * size) < masked_frac
        data[masked] = MASKED
        meta = TileMeta(
            tile_id=f"synthetic-{no}",
            year=2024,
            level_m=level_m,
            epsg=epsg,
            zone=zone,
            transform=(float(level_m), 0.0, x0, 0.0, level_m if south_up else -float(level_m), y0),
            height=size,
            width=size,
            valid_cells=int((~masked).sum()),
            source_url="synthetic",
        )
        write_tile(layer_dir, meta, data.reshape(size, size, DIM))
    return centres


# ---- a real postgres:16 for store and migration tests ----------------------------------------------------------------

PG_DSN_ENV = "EARTHGREP_TEST_PG_DSN"  # e.g. postgresql://postgres:test@127.0.0.1:5432/postgres (CI service)
PG_IMAGE = "postgres:16"


async def _wait_for_postgres(dsn: str, timeout_s: float) -> None:
    import asyncio

    import asyncpg

    deadline = time.monotonic() + timeout_s
    while True:
        try:
            conn = await asyncpg.connect(dsn, timeout=2)
            await conn.close()
            return
        except TimeoutError, OSError, asyncpg.PostgresError:
            if time.monotonic() > deadline:
                raise
            await asyncio.sleep(0.3)


@contextlib.contextmanager
def postgres_server(timeout_s: float = 60) -> Generator[str | None]:
    """DSN of a plain postgres:16 server for tests: $EARTHGREP_TEST_PG_DSN if set, else a throwaway docker container
    (removed afterwards), else None (no docker: callers skip). Make a database per test with `fresh_database`."""
    import asyncio

    if os.environ.get(PG_DSN_ENV):
        yield os.environ[PG_DSN_ENV]
        return
    if shutil.which("docker") is None:
        yield None
        return
    run = ["docker", "run", "-d", "--rm", "-e", "POSTGRES_PASSWORD=test", "-p", "127.0.0.1::5432", PG_IMAGE]
    try:
        cid = subprocess.run(run, capture_output=True, text=True, check=True, timeout=120).stdout.strip()
    except subprocess.SubprocessError, OSError:
        yield None  # docker installed but not running
        return
    try:
        port = (
            subprocess.run(["docker", "port", cid, "5432/tcp"], capture_output=True, text=True, check=True, timeout=30)
            .stdout.split(":")[-1]
            .strip()
        )
        dsn = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
        asyncio.run(_wait_for_postgres(dsn, timeout_s))
        yield dsn
    finally:
        subprocess.run(["docker", "rm", "-f", cid], capture_output=True, check=False, timeout=60)


async def fresh_database(server_dsn: str) -> str:
    """Create an empty database on the server; returns its DSN."""
    import asyncpg

    name = f"t_{uuid.uuid4().hex[:12]}"
    conn = await asyncpg.connect(server_dsn, timeout=10)
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    base, _, _ = server_dsn.rpartition("/")
    return f"{base}/{name}"
