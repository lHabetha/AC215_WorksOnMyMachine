"""LR timing check (CP4: "LR finishes within 45 s everywhere"): one refine round per scope against a search service.

    uv run python -m earthgrep_agents.v2.evals.lr_timing --url http://localhost:9200 \
        --scope US-RI --scope US-MA --scope US-TX --scope US [--concurrent 2] [--limit-s 45] [--out lr.json]

Per scope: an initial search (`scan_rule=base`, 100 places with their best cells) with a fixed random direction, then
`POST /v1/lr` with the top 30 places as yes and ranks 71-100 as no (the scan depth depends on the scope, not on the
labels, so synthetic labels time it fairly), the default 20,000 background cells and 100 places back. Reports the
service's read / fit / scan ms and the client's wall time; `--concurrent N` sends N LR calls at once (the box runs at
most 2, so a third waits: that wait counts too). Exits 1 when any wall time is over the limit. The token comes from
$SEARCH_INTERNAL_TOKEN; it is never printed. A `--scope` value is a comma-separated region list or `scope:<id>`.
"""

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict, dataclass

import numpy as np

from earthgrep.agent_schemas import DEFAULT_POTENTIAL
from earthgrep.runlog import get_logger, run
from earthgrep.search_v2 import LabelledPlace, LrRequest, ScanRule, SearchV2, SearchV2Request

log = get_logger("lr_timing")
LIMIT_S = 45.0
YES_TOP, NO_FROM = 30, 70  # synthetic labels: ranks 1-30 yes, 71-100 no


@dataclass
class LrTiming:
    scope: str
    concurrent: int
    cells_in_scope: int | None
    cells_scanned: int
    initial_ms: float
    read_ms: float
    fit_ms: float
    scan_ms: float
    total_ms: float
    wall_s: float
    sites: int

    def ok(self, limit_s: float) -> bool:
        return self.wall_s <= limit_s


def _where(scope: str) -> dict[str, object]:
    if scope.startswith("scope:"):
        return {"scope_id": scope.removeprefix("scope:")}
    return {"regions": [r.strip() for r in scope.split(",") if r.strip()]}


def direction(seed: int = 7) -> list[float]:
    v = np.random.default_rng(seed).normal(size=64)
    return (v / np.linalg.norm(v)).tolist()


async def lr_request(search: SearchV2, scope: str, anchor: list[float]) -> tuple[LrRequest, float]:
    """The initial round and the LR request built from it; returns the request and the initial search's ms."""
    t0 = time.monotonic()
    first = await search.search(
        SearchV2Request(
            **_where(scope),  # ty: ignore[invalid-argument-type]
            vector=anchor,
            k_sites=DEFAULT_POTENTIAL,
            scan_rule=ScanRule.base,
            return_cells=True,
        )
    )
    initial_ms = (time.monotonic() - t0) * 1000
    places = []
    for rank, s in enumerate(first.sites, 1):
        if not s.cells or YES_TOP < rank <= NO_FROM:
            continue
        places.append(
            LabelledPlace(
                cell_ids=[c.cell_id for c in s.cells],
                y=1 if rank <= YES_TOP else -1,
                weight=1.0,
                place_id=s.site_id,
            )
        )
    if not any(p.y == 1 for p in places):
        raise RuntimeError(f"{scope}: the initial search returned no places with cells")
    req = LrRequest(**_where(scope), anchor=anchor, places=places, k_sites=DEFAULT_POTENTIAL)  # ty: ignore[invalid-argument-type]
    return req, initial_ms


async def time_scope(search: SearchV2, scope: str, concurrent: int = 1, seed: int = 7) -> list[LrTiming]:
    req, initial_ms = await lr_request(search, scope, direction(seed))

    async def one() -> LrTiming:
        t0 = time.monotonic()
        r = await search.lr(req)
        t = LrTiming(
            scope=scope, concurrent=concurrent, cells_in_scope=r.stats.cells_in_scope,
            cells_scanned=r.stats.cells_scanned, initial_ms=round(initial_ms, 1), read_ms=r.timings.read_ms,
            fit_ms=r.timings.fit_ms, scan_ms=r.timings.scan_ms, total_ms=r.timings.total_ms,
            wall_s=round(time.monotonic() - t0, 2), sites=len(r.sites),
        )  # fmt: skip
        log.info("lr timing", extra=asdict(t))
        return t

    return list(await asyncio.gather(*(one() for _ in range(concurrent))))


def table(rows: list[LrTiming], limit_s: float) -> str:
    head = f"{'scope':<24} {'n':>2} {'in scope':>14} {'scanned':>13} {'read':>7} {'fit':>7} {'scan':>8} {'wall s':>7}"
    lines = [head]
    for t in rows:
        lines.append(
            f"{t.scope[:24]:<24} {t.concurrent:>2} {t.cells_in_scope or 0:>14,} {t.cells_scanned:>13,} "
            f"{t.read_ms:>7.0f} {t.fit_ms:>7.0f} {t.scan_ms:>8.0f} {t.wall_s:>7.2f}"
            + ("" if t.ok(limit_s) else "  OVER")
        )
    return "\n".join(lines)


async def amain(search: SearchV2, scopes: list[str], concurrent: list[int], limit_s: float) -> list[LrTiming]:
    rows: list[LrTiming] = []
    for scope in scopes:
        for n in concurrent:
            rows += await time_scope(search, scope, n)
    return rows


def main(argv: list[str] | None = None) -> int:
    import os

    from earthgrep_agents.v2.search_client import HttpSearchV2

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", required=True)
    ap.add_argument("--scope", action="append", default=[])
    ap.add_argument("--concurrent", type=int, action="append", default=[])
    ap.add_argument("--limit-s", type=float, default=LIMIT_S)
    ap.add_argument("--timeout-s", type=float, default=120)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    scopes = a.scope or ["US-RI", "US-MA", "US-TX", "US"]

    async def go() -> list[LrTiming]:
        search = HttpSearchV2(a.url, os.environ.get("SEARCH_INTERNAL_TOKEN"), timeout_s=a.timeout_s)
        try:
            return await amain(search, scopes, a.concurrent or [1], a.limit_s)
        finally:
            await search.aclose()

    with run() as run_id:
        rows = asyncio.run(go())
        print(f"run_id {run_id}\n{table(rows, a.limit_s)}")
        if a.out:
            with open(a.out, "w") as f:
                json.dump({"run_id": run_id, "limit_s": a.limit_s, "rows": [asdict(t) for t in rows]}, f, indent=1)
    over = [t for t in rows if not t.ok(a.limit_s)]
    if over:
        print(f"{len(over)} LR call(s) over {a.limit_s:.0f} s")
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main())
