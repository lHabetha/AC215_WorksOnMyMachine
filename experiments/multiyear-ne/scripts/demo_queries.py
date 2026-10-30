"""Example multiyear queries through the search service (POST /v1/change and /v1/search on older layers), no agent.

Runs on the research VM, where the New England layers 2017-2025 are on local disk, with the search service's own
code in-process (fastapi TestClient, EARTHGREP_CHANGE=1):

    uv run python scripts/demo_queries.py            # -> $EG_WORK/demo-<run_id>.json (input of demo_page.py)

Each query stands in for what the v2 agent would do once it handles years (docs/agent/multiyear.md): a query vector
from examples, per-year "is X" lines at the 10th percentile of the examples' cell scores, one service call. The
examples and lines are the ones measured in this experiment, so the numbers match the README:
1. solar farms built in New England 2018 -> 2023: held-out NY/NJ/PA solar seeds (score run draw 0), gained;
2. the same, built on farmland: plus the condition "farmland score in 2018 >= p10 of farmland seeds" (README §T6 /
   plan §6.10);
3. forest lost in New England since 2020: OSM forest seeds (NY/NJ/PA, Hansen-checked) in 2020, lost, 2020 -> 2025;
4. areas that became developed since 2017: OSM developed seeds (NLCD-checked), gained, 2017 -> 2025;
5. solar farms in Massachusetts in 2019 (one older layer, /v1/search on l40-2019): 30 USPVDB sites in MA that
   operated before 2017 as the examples, the way the agent takes examples from inside the scope, and left out of the
   results.
Every site is labelled at its best cell with the truth this experiment uses: USPVDB footprints (D11 year rule),
Hansen GFC loss year, Annual NLCD class in both years.
"""

import json
import os
import time

import geopandas as gpd
import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger, run
from multiyear_ne import forest, nlcd
from multiyear_ne.change import seed_file, seed_vectors
from multiyear_ne.gonogo import NEW, OTHER, STABLE, Truth, line
from multiyear_ne.layers import NE, WORK, Shard
from multiyear_ne.truth import footprints

log = get_logger("multiyear-ne")
SCORE_RUN = WORK / "20261027T201014Z-33f1cd1e"  # solar seeds, draw 0
PCT = 10
K_SITES = 100
NLCD_YEARS = range(2017, 2026)


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def concept(name: str, year: int, line_years: tuple[int, ...]) -> tuple[list[float], dict[int, float]]:
    """(q from the concept's seeds in `year`, {year: p10 of the seeds' cell scores}) for forest/developed/farmland."""
    seeds = gpd.read_parquet(seed_file(name, 0))
    sv = {y: seed_vectors(seeds, y) for y in {year, *line_years}}
    q = unit(np.mean([unit(v.mean(axis=0)) for v in sv[year] if len(v)], axis=0)).astype(np.float32)
    lines = {y: float(np.percentile(np.concatenate([v for v in sv[y] if len(v)]) @ q, PCT)) for y in line_years}
    return q.tolist(), lines


class Labels:
    """Truth at a cell: USPVDB footprint status, Hansen loss, NLCD class per year."""

    def __init__(self) -> None:
        self.solar = Truth()
        self.hansen = {r: np.load(forest.OUT / f"{r}.npz") for r in NE}
        self.nlcd = {r: np.load(nlcd.OUT / f"{r}.npz") for r in NE}

    def at(self, region: str, cell: int) -> dict:
        out: dict = {}
        for name, z in (("hansen", self.hansen[region]), ("nlcd", self.nlcd[region])):
            ids = z["ids"]
            i = int(np.searchsorted(ids, np.uint64(cell)))
            if i < len(ids) and ids[i] == np.uint64(cell):
                if name == "hansen":
                    out["hansen_loss_year"] = int(z["lossyear"][i]) + 2000 if z["lossyear"][i] else None
                    out["tree_cover_2000"] = round(float(z["tc2000"][i]))
                else:
                    out["nlcd"] = {y: int(c) for y, c in zip(NLCD_YEARS, z["cls"][i], strict=True)}
        return out

    def solar_status(self, cells: np.ndarray, a: int, b: int) -> list[tuple[str, int | None]]:
        lab, _ = self.solar.label(cells, a, b)
        t = self.solar
        out = []
        for lb, cell in zip(lab.tolist(), cells.tolist(), strict=True):
            lo, hi = (
                np.searchsorted(t.cells, np.uint64(cell), "left"),
                np.searchsorted(t.cells, np.uint64(cell), "right"),
            )
            years = sorted(int(t.year[f]) for f in t.fac[lo:hi])  # every footprint under the cell; label picks one
            year = None
            if lb == NEW:
                year = next((y for y in years if a < y < b), None)
            elif lb == STABLE:
                year = next((y for y in years if y < a), None)
            elif years:
                year = years[0]
            out.append(({NEW: "new", STABLE: "older", OTHER: "none"}.get(lb, "dont_care"), year))
        return out


def main() -> None:
    os.environ.update(
        EARTHGREP_INDEX_DIR=os.environ.get("EG_INDEX", "/data/index"),
        EARTHGREP_LAYER="l40-2025",
        EARTHGREP_CACHE_DIR=str(WORK.parent / "change-cache"),
        EARTHGREP_CHANGE="1",
        SEARCH_INTERNAL_TOKEN="t",
        EARTHGREP_WORKERS="8",
    )
    from fastapi.testclient import TestClient

    from earthgrep_search.app import app

    meta = json.loads((SCORE_RUN / "seeds.json").read_text())
    solar_q = meta["q"]
    farm_q, farm_lines = concept("farmland", 2018, (2018,))
    forest_q, forest_lines = concept("forest", 2020, (2020, 2025))
    dev_q, dev_lines = concept("developed", 2025, (2017, 2025))

    # query 5's examples: MA USPVDB sites that operated before 2017, >= 1 ha, their 2019 vectors
    g = footprints("uspvdb")
    ma = g[(g["state"] == "MA") & (g["year"] < 2017) & (g["area_ha"] >= 1)].sample(30, random_state=0)
    ids, vecs = Shard(2019, "US-MA").gather(np.concatenate([np.asarray(c, np.uint64) for c in ma["cells"]]))
    dec = decode(vecs)
    means = [unit(dec[np.isin(ids, np.asarray(c, np.uint64))].mean(axis=0)) for c in ma["cells"]]
    ma_q = unit(np.mean(means, axis=0)).astype(np.float32).tolist()
    ma_exclude = [(float(p.x), float(p.y)) for p in ma.geometry.representative_point()]

    queries = [
        {
            "id": "solar-built",
            "question": "Solar farms built in New England between 2018 and 2023",
            "years": [2018, 2023],
            "truth": "solar",
            "endpoint": "/v1/change",
            "body": {
                "vector": solar_q,
                "layer_from": "l40-2018",
                "layer_to": "l40-2023",
                "direction": "gained",
                "line_from": line(meta, 2018, PCT),
                "line_to": line(meta, 2023, PCT),
            },
            "examples": "30 USPVDB solar farms in NY, NJ and PA that operated before 2017 (held out of New England)",
        },
        {
            "id": "farmland-to-solar",
            "question": "Farmland converted to solar farms in New England, 2018 to 2023",
            "years": [2018, 2023],
            "truth": "solar",
            "endpoint": "/v1/change",
            "body": {
                "vector": solar_q,
                "layer_from": "l40-2018",
                "layer_to": "l40-2023",
                "direction": "gained",
                "line_from": line(meta, 2018, PCT),
                "line_to": line(meta, 2023, PCT),
                "conditions": [{"vector": farm_q, "layer": "from", "min": farm_lines[2018]}],
            },
            "examples": "the solar examples above, plus 30 OSM farmland and meadow polygons in NY, NJ and PA that NLCD "
            "calls pasture or crops in every year (the condition, in 2018)",
        },
        {
            "id": "forest-lost",
            "question": "Forest lost in New England since 2020",
            "years": [2020, 2025],
            "truth": "hansen",
            "endpoint": "/v1/change",
            "body": {
                "vector": forest_q,
                "layer_from": "l40-2020",
                "layer_to": "l40-2025",
                "direction": "lost",
                "line_from": forest_lines[2020],
                "line_to": forest_lines[2025],
            },
            "examples": "30 OSM forest and wood polygons in NY, NJ and PA that Hansen shows as stable forest",
        },
        {
            "id": "became-developed",
            "question": "Areas in New England that became developed since 2017",
            "years": [2017, 2025],
            "truth": "nlcd",
            "endpoint": "/v1/change",
            "body": {
                "vector": dev_q,
                "layer_from": "l40-2017",
                "layer_to": "l40-2025",
                "direction": "gained",
                "line_from": dev_lines[2017],
                "line_to": dev_lines[2025],
            },
            "examples": "30 OSM residential, commercial, industrial and retail polygons in NY, NJ and PA that NLCD "
            "calls developed in every year",
        },
        {
            "id": "solar-2019",
            "question": "Solar farms in Massachusetts in 2019",
            "years": [2019],
            "truth": "solar-year",
            "endpoint": "/v1/search",
            "body": {"vector": ma_q, "layer": "l40-2019", "regions": ["US-MA"], "exclude": ma_exclude},
            "examples": "30 USPVDB solar farms in Massachusetts that operated before 2017, left out of the results",
        },
    ]
    labels = Labels()
    with run() as run_id, TestClient(app) as c:
        while not c.get("/health").json()["loaded"]:
            time.sleep(1)
        out: dict = {"run_id": run_id, "queries": []}
        for qd in queries:
            body = {"regions": NE, "k_sites": K_SITES} | qd["body"]
            for attempt in range(2):  # the second call is the warm time (row indexes built, pages cached)
                t0 = time.time()
                r = c.post(qd["endpoint"], json=body, headers={"X-Internal-Token": "t"})
                wall = time.time() - t0
                r.raise_for_status()
                log.info("demo query", extra={"query": qd["id"], "attempt": attempt, "s": round(wall, 2)})
            res = r.json()
            sites = res["sites"]
            cells = np.array([np.uint64(s["site_id"].split(":")[1]) for s in sites], np.uint64)
            if qd["truth"] in ("solar", "solar-year"):
                a, b = (qd["years"][0], qd["years"][1]) if qd["truth"] == "solar" else (qd["years"][0], 9999)
                status = labels.solar_status(cells, a, b)
            else:
                status = [(None, None)] * len(sites)
            rows = []
            for rank, (s, cell, (st, year)) in enumerate(zip(sites, cells, status, strict=True), start=1):
                row = {k: s[k] for k in ("lon", "lat", "region", "cell_count", "area_m2") if k in s}
                row |= {"rank": rank, "cell": int(cell)}
                row |= {k: s[k] for k in ("change", "score_from", "score_to", "conditions", "similarity") if k in s}
                row |= labels.at(s["region"], int(cell))
                if st is not None:
                    row |= {"uspvdb": st, "uspvdb_year": year}
                rows.append(row)
            stats = {k: v for k, v in res["stats"].items() if not isinstance(v, list | dict) or k == "build_ids"}
            qd_out = {k: v for k, v in qd.items() if k != "body"}
            qd_out["request"] = {k: v for k, v in body.items() if k not in ("vector", "exclude", "conditions")}
            if "conditions" in body:
                qd_out["request"]["conditions"] = [
                    {k: v for k, v in x.items() if k != "vector"} for x in body["conditions"]
                ]
            out["queries"].append(qd_out | {"stats": stats, "warm_s": round(wall, 2), "sites": rows})
            print(qd["id"], f"{wall:.1f} s", len(rows), "sites", flush=True)
        path = WORK / f"demo-{run_id}.json"
        path.write_text(json.dumps(out, indent=1, default=float))
        print(path)


if __name__ == "__main__":
    main()
