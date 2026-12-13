"""Capacity and build year for search results that show US power plants (docs/ms5/energy-capacity.md).

Reads the OSM database's `energy_query` table (infra/aws/osm/energy.sql: EIA-860M plants with USPVDB/USWTDB/OSM
outlines, plus OSM-only plants), with the same DSN and read-only role as osm_find (EARTHGREP_OSM_DSN, osm_reader).

One query per round: every result's outline (or centre) is matched to the closest operating asset of the asked
categories whose footprint intersects the outline, else whose point lies within `radius_m` of the centre. Registry
rows win over OSM-only rows, intersecting over near. A solar result with no match gets an estimate from its own
footprint (`estimate_solar_mw`, the same formula as the SQL function energy_solar_mw, outline 'detected').

Never raises into the caller for data problems: `lookup` returns what it found; connection or SQL errors raise
EnergyUnavailable, which the show tool turns into a warning (the results are still shown, without capacities).
"""

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from earthgrep.agent_schemas import EnergyCategory, EnergyFacts

REGISTRY_SOURCE = "EIA-860M Oct 2026"
ESTIMATE_SOURCE = "estimate from the footprint"
DEFAULT_RADIUS_M = 1000.0  # EIA points sit a median 202 m from the site; 1 km catches the large ones

# energy_estimation_params.json (fitted 11 Dec 2026 on USPVDB v4.0, 5-fold CV median error 19.3 %, 17.0 % with the
# state offsets). Same numbers as energy_solar_mw in infra/aws/osm/energy.sql; tests/test_energy.py checks both agree.
SOLAR_B0, SOLAR_B1, SOLAR_YEAR5 = -8.8236, 0.9164, 0.0836
SOLAR_MOUNTING = {"single": -0.1587, "dual": -0.246}
SOLAR_OUTLINE = {"registry": 0.0, "osm": -0.186, "detected": -0.342}  # detected: provisional (TransitionZero test)
SOLAR_RANGE_80 = (0.675, 1.461)
SOLAR_STATE_OFFSET = {
    "AR": -0.1682, "AZ": 0.0791, "CA": 0.0735, "CO": -0.1366, "CT": 0.1102, "FL": 0.2333, "GA": -0.0258,
    "HI": 0.305, "IL": -0.1751, "IN": 0.0435, "KS": -0.2072, "MA": 0.0378, "MD": 0.0099, "ME": 0.038,
    "MI": -0.1267, "MN": -0.2758, "MO": 0.0864, "NC": 0.0018, "NJ": 0.2644, "NM": -0.1012, "NV": 0.0661,
    "NY": -0.052, "OH": -0.0098, "OR": -0.0603, "PA": 0.1021, "RI": 0.099, "SC": -0.0839, "TN": -0.086,
    "TX": 0.033, "UT": -0.0551, "VA": 0.136, "VT": -0.2079, "WI": -0.0763,
}  # fmt: skip
MIN_ESTIMATE_M2 = 2000.0  # smaller footprints are rooftops or noise: no estimate


class EnergyUnavailable(Exception):
    """The energy tables cannot be read (no DSN, database down, tables not loaded)."""


@dataclass(frozen=True)
class EnergyPlace:
    """What the lookup needs of one result: a key, its outline (GeoJSON) or centre, its area and its region."""

    key: str
    lon: float
    lat: float
    geometry: dict[str, Any] | None = None
    area_m2: float | None = None
    region: str | None = None  # "US-TX"; places outside the US get nothing

    @property
    def state(self) -> str | None:
        r = self.region or ""
        return r[3:] if r.startswith("US-") and len(r) == 5 else None


def estimate_solar_mw(
    area_m2: float, state: str | None = None, mounting: str = "fixed", build_year: int | None = None,
    outline: str = "detected",
) -> float | None:  # fmt: skip
    """MW AC of a ground-mounted solar farm from its footprint (energy_solar_mw in energy.sql)."""
    if area_m2 is None or area_m2 <= 0:
        return None
    m = mounting.lower()
    mount = SOLAR_MOUNTING["single"] if "single" in m else SOLAR_MOUNTING["dual"] if "dual" in m else 0.0
    year = 2018 if build_year is None else build_year
    x = SOLAR_B0 + SOLAR_B1 * math.log(area_m2) + mount + SOLAR_YEAR5 * (year - 2018) / 5
    return math.exp(x + SOLAR_OUTLINE.get(outline, 0.0) + SOLAR_STATE_OFFSET.get(state or "", 0.0))


def estimate_facts(place: EnergyPlace) -> EnergyFacts | None:
    """A solar estimate from the result's own footprint (US, at least MIN_ESTIMATE_M2), else None."""
    if place.state is None or place.area_m2 is None or place.area_m2 < MIN_ESTIMATE_M2:
        return None
    mw = estimate_solar_mw(place.area_m2, place.state)
    if mw is None:
        return None
    lo, hi = SOLAR_RANGE_80
    return EnergyFacts(
        category=EnergyCategory.solar_pv, capacity_mw=round(mw, 2), capacity_low_mw=round(mw * lo, 2),
        capacity_high_mw=round(mw * hi, 2), estimate=True, source=ESTIMATE_SOURCE,
    )  # fmt: skip


LOOKUP_SQL = """
WITH p AS (
  SELECT t.k, ST_SetSRID(ST_GeomFromGeoJSON(t.gj), 4326) AS g, ST_SetSRID(ST_MakePoint(t.lon, t.lat), 4326) AS pt
  FROM unnest(%(keys)s::text[], %(gjs)s::text[], %(lons)s::float8[], %(lats)s::float8[]) AS t(k, gj, lon, lat)
)
SELECT p.k, m.id, m.kind, m.category, m.name, m.capacity_mw, m.capacity_low_mw, m.capacity_high_mw, m.storage_mwh,
       m.capacity_is_estimate, m.capacity_source, m.first_year
FROM p CROSS JOIN LATERAL (
  SELECT q.*, (p.g IS NOT NULL AND q.geom && p.g AND ST_Intersects(q.geom, p.g)) AS hit
  FROM energy_query q
  WHERE q.status = 'operating' AND q.category = ANY(%(cats)s::text[])
    AND ((p.g IS NOT NULL AND q.geom && p.g AND ST_Intersects(q.geom, p.g))
         OR (q.geom_point && ST_Expand(p.pt, %(deg)s) AND ST_DWithin(q.geom_point::geography, p.pt::geography, %(radius)s)))
  ORDER BY hit DESC, (q.kind = 'registry') DESC, array_position(%(cats)s::text[], q.category::text),
           ST_Distance(q.geom_point::geography, p.pt::geography)
  LIMIT 1
) m
"""  # noqa: E501


def facts_from_row(row: Sequence[Any]) -> EnergyFacts:
    """A row of LOOKUP_SQL (after the key) as EnergyFacts."""
    _id, kind, cat, name, mw, lo, hi, mwh, est, src, year = row
    estimate = bool(est)
    return EnergyFacts(
        category=EnergyCategory(cat), capacity_mw=_num(mw), capacity_low_mw=_num(lo) if estimate else None,
        capacity_high_mw=_num(hi) if estimate else None, storage_mwh=_num(mwh), first_year=int(year) if year else None,
        estimate=estimate, source=src or (REGISTRY_SOURCE if kind == "registry" else "OpenStreetMap"), name=name,
        asset_id=_id,
    )  # fmt: skip


def _num(v: Any) -> float | None:
    return None if v is None else round(float(v), 3)


class EnergyDb(Protocol):
    """What the show tool reads (a fake in tests and with EARTHGREP_FAKES)."""

    async def lookup(
        self, places: Sequence[EnergyPlace], categories: Sequence[EnergyCategory], radius_m: float = DEFAULT_RADIUS_M
    ) -> dict[str, EnergyFacts]: ...


class PgEnergyDb:
    """EnergyDb on a psycopg AsyncConnection to the OSM database."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    async def lookup(
        self, places: Sequence[EnergyPlace], categories: Sequence[EnergyCategory], radius_m: float = DEFAULT_RADIUS_M
    ) -> dict[str, EnergyFacts]:
        import psycopg

        us = [p for p in places if p.state is not None]
        if not us or not categories:
            return {}
        params = {
            "keys": [p.key for p in us], "gjs": [json.dumps(p.geometry) if p.geometry else None for p in us],
            "lons": [p.lon for p in us], "lats": [p.lat for p in us], "cats": [c.value for c in categories],
            "radius": radius_m, "deg": radius_m / 20_000,  # >= radius in degrees up to ~80 degrees latitude
        }  # fmt: skip
        try:
            cur = await self.conn.execute(LOOKUP_SQL, params)
            rows = await cur.fetchall()
        except psycopg.Error as e:
            raise EnergyUnavailable(str(e).strip().splitlines()[0][:160]) from e
        return {str(r[0]): facts_from_row(r[1:]) for r in rows}


class FakeEnergyDb:
    """No database: every US place gets nothing from the registry (solar estimates are added by the caller)."""

    def __init__(self, known: dict[str, EnergyFacts] | None = None) -> None:
        self.known = known or {}

    async def lookup(
        self, places: Sequence[EnergyPlace], categories: Sequence[EnergyCategory], radius_m: float = DEFAULT_RADIUS_M
    ) -> dict[str, EnergyFacts]:
        cats = set(categories)
        return {p.key: f for p in places if (f := self.known.get(p.key)) is not None and f.category in cats}


async def facts_for(
    db: EnergyDb, places: Sequence[EnergyPlace], categories: Sequence[EnergyCategory],
    radius_m: float = DEFAULT_RADIUS_M,
) -> dict[str, EnergyFacts]:  # fmt: skip
    """Registry/OSM facts per place key, plus a footprint estimate for unmatched solar places when solar is asked."""
    found = await db.lookup(places, categories, radius_m)
    if EnergyCategory.solar_pv in categories:
        for p in places:
            if p.key not in found and (est := estimate_facts(p)) is not None:
                found[p.key] = est
    return found
