"""Try multiyear queries on New England: a small web app for the team, on the research VM (not production).

    uvicorn multiyear_ne.tryit:app --host 127.0.0.1 --port 8080     # next to the search service on 127.0.0.1:9200

The v2 agent cannot search other years yet (docs/agent/multiyear.md). This app does by hand what it would do, for
the New England layers 2017-2025 on the VM's disk:
1. **Examples.** One of the concepts measured in this experiment (solar: 30 USPVDB farms in NY/NJ/PA that operated
   before 2017; forest, developed, farmland: 30 OSM polygons each in NY/NJ/PA checked against Hansen or NLCD), or any
   OSM tag ("leisure=golf_course"): up to 60 random OSM polygons with that tag inside the chosen states, read from the
   shared PostGIS ($OSM_DSN), left out of the results.
2. **Existed then.** An example counts only if its mean vector in the two years compared agrees (cos >= 0.90): OSM is
   today's map, and a solar farm built in 2022 is no example of solar in 2019.
3. **Query and lines.** q = unit mean of the kept examples in the year the cell must be X (the later year for
   gained, the earlier for lost, the year itself for one-year searches); each year's "is X" line = 10th percentile of
   q . v over the kept examples' cells in that year (plan §4 step 3, as /v1/change was measured).
4. **One call** to the search service: POST /v1/change (gained or lost between two years, optionally "was <concept>"
   in the earlier year as a condition) or /v1/search on one older layer.
5. **Labels and photos.** Each site's best cell is labelled with USPVDB (a footprint and its year), Hansen forest loss
   year and the NLCD class in both years; NAIP chips come from the campaigns nearest the two years (New England:
   2016, 2018, 2021, 2023; Maine from 2018).
Vectors of example cells are read from the local layers through the search service's per-region row index
(earthgrep_search.change.RowIndex), the same files /v1/change uses.
"""

import json
import os
import re
import threading
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from typing import Literal

import geopandas as gpd
import httpx
import numpy as np
import psycopg
import shapely
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from earthgrep.runlog import get_logger
from earthgrep_search.change import RowIndex, scores_of
from earthgrep_search.index import Build, load_build, resolve_build_dir
from multiyear_ne import change, forest, nlcd, score
from multiyear_ne.gonogo import Truth
from multiyear_ne.layers import INDEX, NE, WORK, YEARS

log = get_logger("multiyear-ne")
SEARCH_URL = os.environ.get("EG_SEARCH_URL", "http://127.0.0.1:9200")
TOKEN = os.environ.get("SEARCH_INTERNAL_TOKEN", "")
NAIP_PARTS = Path(os.environ.get("EG_NAIP_PARTS", "/data/naip-catalogue"))
CACHE = Path(os.environ.get("EG_CHANGE_CACHE", str(WORK.parent / "change-cache"))) / "rowidx"
PRESETS = ("solar", "forest", "developed", "farmland")
CAMPAIGNS = (2016, 2018, 2021, 2023)  # NAIP in New England (plan §5.1); Maine has no 2016
PCT = 10
EXISTED_COS = 0.90
MAX_OSM = 60
TAG_RE = re.compile(r"^([a-z_:]{1,40})=([A-Za-z0-9_:\- ]{1,60})$")
OSM_SQL = """
SELECT p.osm_id, ST_AsBinary(p.geom) AS wkb
FROM osm_polygons p, regions r
WHERE r.id = %(region)s AND p.tags @> %(tag)s::jsonb AND p.area_m2 BETWEEN 2e3 AND 5e6 AND p.geom && r.geom
  AND ST_Intersects(r.geom, ST_Point((ST_XMin(p.geom) + ST_XMax(p.geom)) / 2, (ST_YMin(p.geom) + ST_YMax(p.geom)) / 2,
                                     4326))
LIMIT 2000
"""
NLCD_NAMES = {
    11: "water", 21: "developed, open space", 22: "developed, low", 23: "developed, medium", 24: "developed, high",
    31: "barren", 41: "deciduous forest", 42: "evergreen forest", 43: "mixed forest", 52: "shrub", 71: "grassland",
    81: "pasture / hay", 82: "crops", 90: "woody wetland", 95: "herbaceous wetland",
}  # fmt: skip


# ---- examples and vectors -----------------------------------------------------------------------------------------


class Examples(BaseModel):
    key: str
    source: str  # one line for the page
    regions: list[str]
    cells: list[list[int]]
    points: list[tuple[float, float]] = []  # (lon, lat): left out of the results (OSM examples inside the scope)


@cache
def build(year: int) -> Build:
    layer = f"l40-{year}"
    return load_build(resolve_build_dir(INDEX, layer), layer)


ROWIDX = RowIndex(CACHE)
EYE = np.eye(64, dtype=np.float32)


def cell_vectors(year: int, ex: Examples) -> list[np.ndarray]:
    """Decoded vectors of each example's cells in one year (rows of the identity: the vectors themselves)."""
    ids = np.concatenate([np.asarray(c, np.uint64) for c in ex.cells])
    owner = np.concatenate([np.full(len(c), i) for i, c in enumerate(ex.cells)])
    regions = [ex.regions[i] for i in owner.tolist()]
    vec, found = scores_of(build(year), ROWIDX, EYE, ids, regions)
    return [vec[(owner == i) & found] for i in range(len(ex.cells))]


@cache
def preset(name: str) -> Examples:
    if name == "solar":
        seeds = score.pick_seeds(0, 30)
        src = "30 USPVDB solar farms in NY, NJ and PA that operated before 2017 (held out of New England)"
        return Examples(
            key=name, source=src, regions=[f"US-{s['state']}" for s in seeds],
            cells=[[int(c) for c in s["cells"]] for s in seeds],
        )  # fmt: skip
    g = gpd.read_parquet(change.seed_file(name, 0))
    src = {
        "forest": "30 OSM forest and wood polygons in NY, NJ and PA that Hansen shows as stable forest",
        "developed": "30 OSM residential, commercial, industrial and retail polygons in NY, NJ and PA, developed in "
        "NLCD every year",
        "farmland": "30 OSM farmland and meadow polygons in NY, NJ and PA, pasture or crops in NLCD every year",
    }[name]
    return Examples(key=name, source=src, regions=list(g["region"]), cells=[[int(c) for c in x] for x in g["cells"]])


OSM_CACHE: dict[tuple[str, tuple[str, ...]], Examples] = {}


def osm_examples(tag: str, regions: list[str]) -> Examples:
    key = (tag.strip(), tuple(sorted(regions)))
    if key not in OSM_CACHE:
        OSM_CACHE[key] = _osm_examples(*key)
    return OSM_CACHE[key]


def _osm_examples(tag: str, regions: tuple[str, ...]) -> Examples:
    m = TAG_RE.match(tag)
    if not m:
        raise HTTPException(422, "an OSM tag looks like key=value, e.g. leisure=golf_course")
    dsn = os.environ.get("OSM_DSN")
    if not dsn:
        raise HTTPException(503, "OSM tags need the shared PostGIS ($OSM_DSN), which this app was started without")
    rows = []
    with psycopg.connect(dsn, connect_timeout=10) as con:
        for region in regions:
            got = con.execute(OSM_SQL, {"region": region, "tag": json.dumps({m.group(1): m.group(2)})}).fetchall()
            rows += [(region, r[0], r[1]) for r in got]
    if not rows:
        raise HTTPException(422, f"no OSM polygons tagged {tag} in {', '.join(regions)}")
    pick = np.random.default_rng(0).permutation(len(rows))[:MAX_OSM]
    regs, cells, pts = [], [], []
    for i in pick.tolist():
        region, _, wkb = rows[i]
        geom = shapely.from_wkb(bytes(wkb))
        regs.append(region)
        cells.append([int(c) for c in forest.polygon_cells(geom)])
        p = geom.representative_point()
        pts.append((float(p.x), float(p.y)))
    src = f"{len(pick)} of {len(rows)} OSM polygons tagged {tag} in the chosen states (left out of the results)"
    return Examples(key=f"osm:{tag}", source=src, regions=regs, cells=cells, points=pts)


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def concept(ex: Examples, anchor: int, years: tuple[int, ...], existed: tuple[int, int]) -> dict:
    """q from the kept examples in `anchor`, lines in `years`; kept = examples whose mean vectors in the two
    `existed` years agree (cos >= EXISTED_COS)."""
    vy = {y: cell_vectors(y, ex) for y in {anchor, *years, *existed}}
    a, b = (vy[existed[0]], vy[existed[1]])
    keep = [
        i for i in range(len(ex.cells))
        if len(a[i]) and len(b[i]) and float(unit(a[i].mean(axis=0)) @ unit(b[i].mean(axis=0))) >= EXISTED_COS
    ]  # fmt: skip
    if len(keep) < 3:
        raise HTTPException(
            422, f"only {len(keep)} of {len(ex.cells)} examples look the same in {existed[0]} and {existed[1]}: too "
            "few to build a query (try other years or another tag)",
        )  # fmt: skip
    q = unit(np.mean([unit(vy[anchor][i].mean(axis=0)) for i in keep], axis=0)).astype(np.float32)
    lines = {y: float(np.percentile(np.concatenate([vy[y][i] for i in keep]) @ q, PCT)) for y in years}
    return {"q": q, "lines": lines, "kept": len(keep), "of": len(ex.cells), "keep": keep}


# ---- labels -------------------------------------------------------------------------------------------------------


class Labels:
    def __init__(self) -> None:
        self.solar = Truth()
        self.z: dict[tuple[str, str], dict[str, np.ndarray]] = {}
        self.lock = threading.Lock()

    def arrays(self, kind: str, region: str) -> dict[str, np.ndarray]:
        with self.lock:
            if (kind, region) not in self.z:
                f = np.load((forest.OUT if kind == "hansen" else nlcd.OUT) / f"{region}.npz")
                self.z[(kind, region)] = {k: f[k] for k in f.files}
            return self.z[(kind, region)]

    def at(self, region: str, cell: int, years: list[int]) -> dict:
        out: dict = {}
        c = np.uint64(cell)
        lo, hi = np.searchsorted(self.solar.cells, c, "left"), np.searchsorted(self.solar.cells, c, "right")
        if hi > lo:
            out["uspvdb_year"] = int(min(self.solar.year[self.solar.fac[lo:hi]]))
        h = self.arrays("hansen", region)
        i = int(np.searchsorted(h["ids"], c))
        if i < len(h["ids"]) and h["ids"][i] == c and h["lossyear"][i]:
            out["hansen_loss_year"] = int(h["lossyear"][i]) + 2000
        n = self.arrays("nlcd", region)
        i = int(np.searchsorted(n["ids"], c))
        if i < len(n["ids"]) and n["ids"][i] == c:
            out["nlcd"] = [[y, NLCD_NAMES.get(int(n["cls"][i, y - 2017]), str(int(n["cls"][i, y - 2017])))]
                           for y in years]  # fmt: skip
        return out


@cache
def labels() -> Labels:
    return Labels()


# ---- NAIP chips ---------------------------------------------------------------------------------------------------


def naip_years(kind: str, a: int, b: int) -> tuple[int, int]:
    """(before, after) campaigns: for a change the newest at or before each year; for one year the campaigns around
    it."""
    before = max([c for c in CAMPAIGNS if c <= a], default=CAMPAIGNS[0])
    if kind == "year":
        return before, min([c for c in CAMPAIGNS if c > before], default=CAMPAIGNS[-1])
    after = max([c for c in CAMPAIGNS if c <= b], default=CAMPAIGNS[-1])
    return before, after if after != before else min([c for c in CAMPAIGNS if c > before], default=after)


@cache
def naip_index(year: int):  # noqa: ANN201 - earthgrep_tools.naip.NaipIndex
    from multiyear_ne.gallery import year_index

    return year_index(NAIP_PARTS, year)


def naip_chip(lon: float, lat: float, year: int) -> dict:
    from multiyear_ne.gallery import chip

    for y in (year, *[c for c in CAMPAIGNS if c > year]):  # Maine has no 2016: the next campaign stands in
        src, when = chip(naip_index(y), lon, lat)
        if src:
            return {"src": src, "date": when, "year": y}
    return {"src": None, "date": "no NAIP photo", "year": year}


# ---- the app ------------------------------------------------------------------------------------------------------


class QueryIn(BaseModel):
    concept: str = Field(description="solar | forest | developed | farmland | osm")
    osm_tag: str | None = None
    kind: Literal["gained", "lost", "year"] = "gained"
    year_from: int = Field(2018, ge=YEARS[0], le=YEARS[-1])
    year_to: int = Field(2023, ge=YEARS[0], le=YEARS[-1])
    regions: list[str] = Field(default_factory=lambda: list(NE), min_length=1)
    was: str | None = None  # gained only: a concept the cell must have been in year_from
    was_tag: str | None = None
    k: int = Field(50, ge=5, le=100)
    # history: the whole-history store (multiyear_ne.historystore); keyframe and exact (every cell of the full layers,
    # exhaustive): multiyear_ne.matched, for the matched comparison
    storage: Literal["full", "history", "keyframe", "exact"] = "full"
    # one-year search on history/keyframe: score the cells that stand in with their 2025 vector by the concept built
    # from the examples' 2025 vectors (a year-Y query scores another year's vector of the same place lower). It moves
    # the lists away from the exact answer (run 20261104T010205Z-3ab72c98, scripts/standin_query.py) but not away
    # from solar farms: by eye on NAIP, sites only it finds are solar as often or more (MA 2019: 11 vs 10 of 21; New
    # England 2019: 6 vs 1 of 44; run 20261104T011516Z-04de8f4b, scripts/standin_gallery.py). False: the year's query
    key_query: bool = True


HIST_T = float(os.environ.get("EG_HIST_T", "0.05"))
_STORE: list = []
_STORE_LOCK = threading.Lock()


def store():  # noqa: ANN201 - multiyear_ne.historystore.HistoryStore, opened on first use (a process pool)
    from multiyear_ne.historystore import HistoryStore, store_dir

    with _STORE_LOCK:
        if not _STORE:
            root = store_dir(HIST_T)
            if not (root / "manifest.json").is_file():
                raise HTTPException(503, f"no whole-history store at {root}")
            _STORE.append(HistoryStore(root))
        return _STORE[0]


_MATCHED: dict = {}


def matched(storage: str):  # noqa: ANN201 - multiyear_ne.matched.KeyframeStore or FullExact
    """The keyframe at the store's threshold (its own pool) or the exhaustive full layers (the store's pool)."""
    from multiyear_ne.matched import FullExact, KeyframeStore, kf_dir

    base = store() if storage == "exact" else None  # outside the lock: store() takes it
    with _STORE_LOCK:
        if storage not in _MATCHED:
            if base is not None:
                _MATCHED[storage] = FullExact(base)
            else:
                root = kf_dir(HIST_T)
                if not (root / "manifest.json").is_file():
                    raise HTTPException(503, f"no keyframe at {root}")
                _MATCHED[storage] = KeyframeStore(root)
        return _MATCHED[storage]


def examples_for(name: str, tag: str | None, regions: list[str]) -> Examples:
    if name in PRESETS:
        return preset(name)
    if name == "osm":
        return osm_examples(tag or "", regions)
    raise HTTPException(422, f"unknown concept {name!r}; use {', '.join(PRESETS)} or osm with a tag")


def run_query(req: QueryIn) -> dict:
    regions = [r for r in req.regions if r in NE]
    if not regions:
        raise HTTPException(422, f"choose states from {', '.join(NE)}")
    a, b = req.year_from, req.year_to
    if req.kind != "year" and a >= b:
        raise HTTPException(422, "year_from must be before year_to")
    t0 = time.perf_counter()
    ex = examples_for(req.concept, req.osm_tag, regions)
    exclude = list(ex.points)
    if req.kind == "year":
        c = concept(ex, a, (a,), (a, YEARS[-1]) if a != YEARS[-1] else (a, a))
        body: dict = {"vector": c["q"].tolist(), "layer": f"l40-{a}", "regions": regions, "k_sites": req.k}
        path = "/v1/search"
    else:
        anchor = b if req.kind == "gained" else a
        c = concept(ex, anchor, (a, b), (a, b))
        body = {
            "vector": c["q"].tolist(), "layer_from": f"l40-{a}", "layer_to": f"l40-{b}", "direction": req.kind,
            "line_from": c["lines"][a], "line_to": c["lines"][b], "regions": regions, "k_sites": req.k,
        }  # fmt: skip
        path = "/v1/change"
        if req.was and req.kind == "gained":
            wx = examples_for(req.was, req.was_tag, regions)
            w = concept(wx, a, (a,), (a, YEARS[-1]))
            body["conditions"] = [{"vector": w["q"].tolist(), "layer": "from", "min": w["lines"][a]}]
            c["was"] = {"source": wx.source, "kept": w["kept"], "of": w["of"], "line": w["lines"][a]}
            exclude += wx.points
    if exclude:
        body["exclude"] = [list(p) for p in exclude[:500]]
    t1 = time.perf_counter()
    if req.storage != "full":
        hs, ex_pts = (store() if req.storage == "history" else matched(req.storage)), body.get("exclude")
        if path == "/v1/search":
            qk = None
            if req.key_query and req.storage in ("history", "keyframe") and a != YEARS[-1]:
                vk = cell_vectors(YEARS[-1], ex)  # the same kept examples, their 2025 vectors
                qk = unit(np.mean([unit(vk[i].mean(axis=0)) for i in c["keep"]], axis=0)).astype(np.float32)
            res = hs.year(np.asarray(body["vector"], np.float32), a, regions, req.k, exclude=ex_pts, q_key=qk)
        else:
            res = hs.change(
                np.asarray(body["vector"], np.float32), a, b, req.kind, body["line_from"], body["line_to"], regions,
                body.get("conditions", []), req.k, exclude=ex_pts,
            )  # fmt: skip
    else:
        try:
            r = httpx.post(SEARCH_URL + path, json=body, headers={"X-Internal-Token": TOKEN}, timeout=180)
        except httpx.HTTPError as e:
            raise HTTPException(503, f"search service unreachable: {e}") from e
        if r.status_code != 200:
            raise HTTPException(r.status_code, f"search service: {r.text[:300]}")
        res = r.json()
    years = [a] if req.kind == "year" else [a, b]
    lab = labels()
    sites = []
    for rank, s in enumerate(res["sites"], start=1):
        cell = int(s["site_id"].split(":")[1])
        row = {k: s[k] for k in ("lon", "lat", "region", "cell_count", "area_m2") if k in s}
        row |= {k: s[k] for k in ("change", "score_from", "score_to", "conditions", "similarity") if k in s}
        sites.append(row | {"rank": rank, "cell": cell} | lab.at(s["region"], cell, years))
    stats = {k: v for k, v in res.get("stats", {}).items() if not isinstance(v, list | dict)}
    out = {
        "query": req.model_dump(),
        "examples": {"source": ex.source, "kept": c["kept"], "of": c["of"]},
        "lines": {str(y): round(v, 4) for y, v in c["lines"].items()},
        "was": c.get("was"),
        "naip": naip_years(req.kind, a, b),
        "stats": stats,
        "seconds": {"examples": round(t1 - t0, 2), "search": round(time.perf_counter() - t1, 2)},
        "sites": sites,
    }
    log.info("tryit query", extra={"query": req.model_dump(), "sites": len(sites), "seconds": out["seconds"]})
    return out


WARM: dict[str, object] = {"done": False, "steps": []}


def warm_up() -> None:
    """Row indexes for every New England year (the files /v1/change joins on) and the NAIP indexes, so the first
    queries are fast; then the preset examples' vectors."""
    for year in YEARS:
        b = build(year)
        for region in NE:
            if region in b.regions:
                ROWIDX.files(b, b.regions.index(region))
        WARM["steps"].append(f"row index {year}")  # type: ignore[union-attr]
    for y in CAMPAIGNS:
        naip_index(y)
    for year in YEARS:  # the seeds' vectors for every year (row indexes of NY/NJ/PA get built on the way)
        for name in PRESETS:
            cell_vectors(year, preset(name))
        WARM["steps"].append(f"examples {year}")  # type: ignore[union-attr]
    labels()
    if store_dir_for_health():  # open the whole-history store (its process pool) and read its files once
        hs = store()
        q = np.ones(64, np.float32) / 8
        for year in YEARS:
            hs.scores(year, q, list(NE))
        WARM["steps"].append("history store")  # type: ignore[union-attr]
    WARM["done"] = True
    log.info("tryit warm", extra={"steps": len(WARM["steps"])})  # type: ignore[arg-type]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    if os.environ.get("EG_TRYIT_WARM", "1") == "1":
        threading.Thread(target=warm_up, name="warm-up", daemon=True).start()
    yield


app = FastAPI(title="earthgrep multiyear try-it", version="0.1", lifespan=lifespan)


@app.get("/api/health")
def health() -> dict:
    try:
        search = httpx.get(SEARCH_URL + "/health", timeout=5).json()
    except httpx.HTTPError as e:
        search = {"status": "unreachable", "error": str(e)}
    return {
        "warm": WARM,
        "search": {k: search.get(k) for k in ("status", "loaded", "layers")},
        "osm": bool(os.environ.get("OSM_DSN")),
        "history_store": store_dir_for_health(),
    }


def store_dir_for_health() -> str | None:
    from multiyear_ne.historystore import store_dir

    root = store_dir(HIST_T)
    return str(root) if (root / "manifest.json").is_file() else None


@app.post("/api/query")
def query(req: QueryIn) -> dict:
    return run_query(req)


@app.get("/api/chip")
def chip(lon: float, lat: float, year: int) -> dict:
    if year not in CAMPAIGNS:
        raise HTTPException(422, f"NAIP years here: {CAMPAIGNS}")
    return naip_chip(lon, lat, year)


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    return (Path(__file__).parent / "tryit.html").read_text()
