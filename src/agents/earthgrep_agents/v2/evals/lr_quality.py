"""Experiment E2: LR quality (golf in MA, solar in TX, runways in CO), through the search service API only.

    uv run python -m earthgrep_agents.v2.evals.lr_quality --url URL --truth golf-ma.geojson --regions US-MA \
        [--examples 12] [--flip 0.1] [--rounds 2] [--seed 0] [--out e2-golf-ma.json]

Truth is a GeoJSON FeatureCollection of the concept's OSM places in the scope (points or outlines, each with an id).
`--examples` of them, picked at random, are the accepted examples; the rest are held out and only used to score.

1. Initial direction m = mean of the examples' vectors (/v1/vectors). Initial search at the base scan rule (0.6 % or n)
   and, for "recall at 0.6 % vs 4 %", the same direction at the LR scan rule.
2. Labels: a result is yes when one of its best cells (or its centre) lies in a truth outline or within --match-m of a
   truth point, else no; --flip of the labels are flipped on purpose (Haiku makes mistakes too).
3. Refine rounds 1..R per variant, each fitting earthgrep.lr locally on the examples + every label so far in that
   variant (cell vectors come back with the search, background cells from /v1/sample) and scanning with the 64
   effective weights at the LR scan rule (the bias does not change the ranking). Variants: anchored or plain
   (m = 0, an ordinary L2 logistic regression), with or without the 20,000 background cells.

Per round: precision of the 100 results against held-out truth, held-out recall, the variant's cumulative held-out
recall, cells scanned and the fit (gamma, C, cv AUC). The Haiku run of E2 comes after the P32 checker. Read-only on the
search service; the token comes from $SEARCH_INTERNAL_TOKEN.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from earthgrep.agent_schemas import DEFAULT_POTENTIAL, EMBED_DIM, LR_BACKGROUND_CELLS
from earthgrep.lr import TrainPlace, build_training_set, checked_place, example_place, fit_training_set
from earthgrep.runlog import get_logger, run
from earthgrep.search_v2 import SampleRequest, ScanRule, SearchV2, SearchV2Request, SiteV2, VectorsCellsRequest
from earthgrep_agents.geometry import in_geometry, metres

log = get_logger("lr_quality")
VARIANTS = (("anchored", True), ("anchored-nobg", False), ("plain", True), ("plain-nobg", False))


@dataclass
class Row:
    variant: str
    round: int
    scan_rule: str
    precision: float  # share of the results that are held-out truth
    recall: float  # held-out truth found by this round
    cum_recall: float  # ... by this variant so far
    yes_labels: int
    no_labels: int
    cells_scanned: int
    ms: float
    gamma: float | None = None
    c: float | None = None
    cv_auc: float | None = None


class Truth:
    def __init__(self, features: list[dict[str, Any]], match_m: float) -> None:
        self.features, self.match_m = features, match_m

    def hits(self, site: SiteV2, ids: set[str]) -> set[str]:
        pts = [(c.lon, c.lat) for c in site.cells or []] or [(site.lon, site.lat)]
        out = set()
        for f in self.features:
            fid, g = str(f["id"]), f["geometry"]
            if fid not in ids:
                continue
            if g["type"] == "Point":
                x, y = g["coordinates"][:2]
                if any(metres(lon, lat, x, y) <= self.match_m for lon, lat in pts):
                    out.add(fid)
            elif any(in_geometry(lon, lat, g) for lon, lat in pts):
                out.add(fid)
        return out


def _centre(g: dict[str, Any]) -> tuple[float, float]:
    """A point on the feature itself (not the mean of ring vertices, which can fall outside an L-shaped farm, and is
    the middle of a line for a runway)."""
    from shapely.geometry import shape

    geom = shape(g)
    p = (
        geom.interpolate(0.5, normalized=True)
        if geom.geom_type in ("LineString", "MultiLineString")
        else (geom.representative_point())
    )
    return float(p.x), float(p.y)


def example_request(features: list[dict[str, Any]]) -> VectorsCellsRequest:
    """Outlines go to /v1/vectors as polygons (the mean over cells inside them, as the agent's examples), the rest as
    a point on the feature."""
    polys = [f for f in features if f["geometry"]["type"] in ("Polygon", "MultiPolygon")][:50]
    ids = {id(f) for f in polys}
    pts = [f for f in features if id(f) not in ids]
    return VectorsCellsRequest(
        points=[{"id": str(f["id"]), "lon": _centre(f["geometry"])[0], "lat": _centre(f["geometry"])[1]} for f in pts],
        polygons=[{"id": str(f["id"]), "geometry": f["geometry"]} for f in polys],
        return_cells=False,
    )


def _site_place(site: SiteV2, score: float) -> TrainPlace | None:
    cells = [c for c in site.cells or [] if c.vector]
    if not cells:
        return None
    return checked_place(
        np.array([c.vector for c in cells]), score, np.array([(c.lon, c.lat) for c in cells]), place_id=site.site_id
    )


class E2:
    def __init__(self, search: SearchV2, truth: dict[str, Any], regions: list[str], a: argparse.Namespace) -> None:
        self.search, self.regions, self.a = search, regions, a
        self.rng = np.random.default_rng(a.seed)
        feats = [f for f in truth["features"] if f.get("geometry")]
        for i, f in enumerate(feats):
            f.setdefault("id", str(i))
        pick = set(self.rng.choice(len(feats), size=min(a.examples, len(feats) - 1), replace=False).tolist())
        self.examples = [f for i, f in enumerate(feats) if i in pick]
        self.held = {str(f["id"]) for i, f in enumerate(feats) if i not in pick}
        self.all_ids = {str(f["id"]) for f in feats}
        self.truth = Truth(feats, a.match_m)
        self.flips: dict[str, bool] = {}

    def label(self, site: SiteV2) -> float:
        yes = bool(self.truth.hits(site, self.all_ids))
        if site.site_id not in self.flips:
            self.flips[site.site_id] = bool(self.rng.random() < self.a.flip)
        return -1.0 if yes == self.flips[site.site_id] else 1.0  # flipped: yes -> no, no -> yes

    async def scan(self, vector: np.ndarray, rule: ScanRule) -> tuple[list[SiteV2], int, float]:
        v = vector / (np.linalg.norm(vector) or 1.0)
        r = await self.search.search(
            SearchV2Request(
                regions=self.regions,
                vector=v.tolist(),
                k_sites=DEFAULT_POTENTIAL,
                scan_rule=rule,
                return_cells=True,
                cell_vectors=True,
            )
        )
        return r.sites, r.stats.cells_scanned, r.stats.ms

    def row(self, variant: str, rnd: int, rule: ScanRule, sites: list[SiteV2], found: set[str], **kw: Any) -> Row:
        hit = [self.truth.hits(s, self.held) for s in sites]
        new = set().union(*hit) if hit else set()
        found |= new
        n = max(1, len(self.held))
        precision = round(sum(bool(h) for h in hit) / max(1, len(sites)), 3)
        recall, cum = round(len(new) / n, 3), round(len(found) / n, 3)
        return Row(
            variant=variant, round=rnd, scan_rule=rule.value, precision=precision, recall=recall, cum_recall=cum, **kw
        )

    async def run(self) -> list[Row]:
        vec = await self.search.vector_cells(example_request(self.examples))
        ex_vecs = [np.asarray(i["vector"]) for i in vec["items"] if i.get("valid") and i.get("vector")]
        if len(ex_vecs) < 3:
            raise RuntimeError(f"only {len(ex_vecs)} examples have vectors, need 3")
        m = np.mean(ex_vecs, axis=0)
        m = m / np.linalg.norm(m)
        examples = [example_place(v.reshape(1, EMBED_DIM)) for v in ex_vecs]
        rows: list[Row] = []
        sites, scanned, ms = await self.scan(m, ScanRule.lr)
        rows.append(
            self.row("initial", 0, ScanRule.lr, sites, set(), yes_labels=0, no_labels=0, cells_scanned=scanned, ms=ms)
        )
        sites, scanned, ms = await self.scan(m, ScanRule.base)
        base_found: set[str] = set()
        rows.append(
            self.row(
                "initial", 0, ScanRule.base, sites, base_found, yes_labels=0, no_labels=0, cells_scanned=scanned, ms=ms
            )
        )
        first = {s.site_id: (s, self.label(s)) for s in sites}
        bg = await self.search.sample(
            SampleRequest(regions=self.regions, n=LR_BACKGROUND_CELLS, seed=self.a.seed, return_vectors=True)
        )
        bcells = [c for c in bg.cells if c.vector]
        bx = np.array([c.vector for c in bcells]).reshape(-1, EMBED_DIM)
        bll = np.array([(c.lon, c.lat) for c in bcells]).reshape(-1, 2)
        for name, use_bg in VARIANTS:
            anchor = m if name.startswith("anchored") else np.zeros(EMBED_DIM)
            labels = dict(first)
            found = set(base_found)
            for rnd in range(1, self.a.rounds + 1):
                tp = examples + [p for s, y in labels.values() if (p := _site_place(s, y)) is not None]
                ts = build_training_set(tp, bx if use_bg else bx[:0], bll if use_bg else bll[:0])
                model = fit_training_set(ts, anchor, seed=self.a.seed)
                sites, scanned, ms = await self.scan(model.weights, ScanRule.lr)
                yes = sum(y > 0 for _, y in labels.values())
                rows.append(
                    self.row(
                        name,
                        rnd,
                        ScanRule.lr,
                        sites,
                        found,
                        yes_labels=yes,
                        no_labels=len(labels) - yes,
                        cells_scanned=scanned,
                        ms=ms,
                        gamma=round(model.gamma, 3),
                        c=model.c,
                        cv_auc=model.cv_auc,
                    )
                )
                for s in sites:
                    labels.setdefault(s.site_id, (s, self.label(s)))
        return rows


def table(rows: list[Row]) -> str:
    out = [
        f"{'variant':<14} {'rnd':>3} {'rule':<5} {'prec':>5} {'recall':>6} {'cum':>5} {'yes':>4} {'no':>4} {'gamma':>6}"
    ]
    for r in rows:
        g = "" if r.gamma is None else f"{r.gamma:.2f}"
        out.append(
            f"{r.variant:<14} {r.round:>3} {r.scan_rule:<5} {r.precision:>5.2f} {r.recall:>6.3f} {r.cum_recall:>5.3f} "
            f"{r.yes_labels:>4} {r.no_labels:>4} {g:>6}"
        )
    return "\n".join(out)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--regions", required=True, help="comma-separated index regions")
    ap.add_argument("--examples", type=int, default=12)
    ap.add_argument("--flip", type=float, default=0.1)
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--match-m", type=float, default=150)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out")
    return ap


def main(argv: list[str] | None = None) -> int:
    import os

    from earthgrep_agents.v2.search_client import HttpSearchV2

    a = parser().parse_args(argv)
    with open(a.truth) as f:
        truth = json.load(f)

    async def go() -> list[Row]:
        search = HttpSearchV2(a.url, os.environ.get("SEARCH_INTERNAL_TOKEN"), timeout_s=120)
        try:
            return await E2(search, truth, a.regions.split(","), a).run()
        finally:
            await search.aclose()

    with run() as run_id:
        rows = asyncio.run(go())
        log.info("e2 done", extra={"rows": len(rows), "truth": a.truth})
        print(f"run_id {run_id}\n{table(rows)}")
        if a.out:
            with open(a.out, "w") as f:
                json.dump({"run_id": run_id, "args": vars(a), "rows": [asdict(r) for r in rows]}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
