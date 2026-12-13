"""earthgrep_tools.energy: the solar estimate, facts from rows, the fake, and (marker `postgis`) the lookup on a
database loaded with infra/aws/osm/energy.sh, EARTHGREP_TEST_OSM_DSN (docs/ms5/energy-capacity.md)."""

import json
import math
import os
from pathlib import Path

import pytest

from earthgrep.agent_schemas import EnergyCategory, EnergyFacts
from earthgrep_tools import energy
from earthgrep_tools.energy import EnergyPlace, FakeEnergyDb, estimate_facts, estimate_solar_mw, facts_for

DSN = os.environ.get("EARTHGREP_TEST_OSM_DSN")
needs_db = pytest.mark.skipif(not DSN, reason="set EARTHGREP_TEST_OSM_DSN to a database loaded by energy.sh")
PARAMS = Path(__file__).parents[3] / "infra/aws/osm/energy_params.json"


def test_constants_match_the_fitted_parameters() -> None:
    p = json.loads(PARAMS.read_text())["solar_pv"]
    c = p["coef"]
    assert (c["b0"], c["b1"], c["b4_year5"]) == (energy.SOLAR_B0, energy.SOLAR_B1, energy.SOLAR_YEAR5)
    assert {"single": c["b2_single_axis"], "dual": c["b3_dual_axis"]} == energy.SOLAR_MOUNTING
    assert p["state_offset"] == energy.SOLAR_STATE_OFFSET
    assert energy.SOLAR_OUTLINE["osm"] == p["outline_offset"]["osm"]
    assert energy.SOLAR_OUTLINE["detected"] == p["outline_offset"]["detected_provisional"]
    assert list(energy.SOLAR_RANGE_80) == p["interval_80pct_multipliers"]


def test_solar_estimate() -> None:
    assert estimate_solar_mw(0) is None
    # 40 ha, Massachusetts, 2022, detected footprint: the value validation.md reports (15.8 MW)
    ma = estimate_solar_mw(400_000, "MA", build_year=2022)
    assert ma is not None
    assert round(ma, 1) == 15.8
    base = estimate_solar_mw(400_000, None, outline="registry")
    assert base is not None
    assert math.isclose(
        estimate_solar_mw(400_000, None, "single-axis", outline="registry") or 0, base * math.exp(-0.1587)
    )
    assert (estimate_solar_mw(800_000, "TX") or 0) > (estimate_solar_mw(400_000, "TX") or 0)


def test_estimate_facts_only_for_us_footprints() -> None:
    est = estimate_facts(EnergyPlace("a", -71.0, 42.0, area_m2=400_000, region="US-MA"))
    assert est is not None
    assert est.estimate
    assert est.category is EnergyCategory.solar_pv
    assert (est.capacity_low_mw or 0) < (est.capacity_mw or 0) < (est.capacity_high_mw or 0)
    assert estimate_facts(EnergyPlace("b", 5.0, 52.0, area_m2=400_000, region="NL")) is None
    assert estimate_facts(EnergyPlace("c", -71.0, 42.0, area_m2=500, region="US-MA")) is None  # a rooftop
    assert estimate_facts(EnergyPlace("d", -71.0, 42.0, area_m2=None, region="US-MA")) is None


def test_facts_from_row() -> None:
    row = ("eia:63352:solar_pv", "registry", "solar_pv", "Gemini Solar Hybrid", 690.0, 690.0, 690.0, None, False,
           "EIA-860M Oct 2026", 2024)  # fmt: skip
    f = energy.facts_from_row(row)
    assert (f.capacity_mw, f.first_year, f.estimate, f.capacity_low_mw) == (690.0, 2024, False, None)
    osm = ("osm:W1", "osm", "solar_pv", None, 4.0, 2.7, 5.8, None, True, "estimate from OSM outline area", None)
    g = energy.facts_from_row(osm)
    assert g.estimate
    assert (g.capacity_low_mw, g.capacity_high_mw) == (2.7, 5.8)


async def test_facts_for_adds_solar_estimates_and_respects_categories() -> None:
    known = {"p1": EnergyFacts(category=EnergyCategory.solar_pv, capacity_mw=50.0, first_year=2021, source="EIA")}
    places = [
        EnergyPlace("p1", -71.0, 42.0, area_m2=900_000, region="US-MA"),
        EnergyPlace("p2", -71.1, 42.1, area_m2=400_000, region="US-MA"),
        EnergyPlace("p3", -71.2, 42.2, area_m2=None, region="US-MA"),
    ]
    got = await facts_for(FakeEnergyDb(known), places, [EnergyCategory.solar_pv])
    assert got["p1"].capacity_mw == 50.0
    assert not got["p1"].estimate
    assert got["p2"].estimate
    assert "p3" not in got
    batteries = await facts_for(FakeEnergyDb(known), places, [EnergyCategory.battery])
    assert batteries == {}  # no solar asked: no estimates, and the solar registry row does not match


@needs_db
async def test_lookup_on_the_loaded_tables() -> None:
    import psycopg

    async with await psycopg.AsyncConnection.connect(DSN or "", autocommit=True) as conn:
        cur = await conn.execute(
            "SELECT asset_id, ST_AsGeoJSON(ST_Envelope(geom_footprint)), ST_X(geom_point), ST_Y(geom_point), state, "
            "capacity_mw FROM energy_assets WHERE category = 'solar_pv' AND status = 'operating' "
            "AND geom_footprint IS NOT NULL ORDER BY capacity_mw DESC LIMIT 3"
        )
        rows = await cur.fetchall()
        assert rows, "energy_assets is empty: load it with infra/aws/osm/energy.sh"
        places = [
            EnergyPlace(str(i), x, y, json.loads(gj), None, f"US-{st}")
            for i, (_a, gj, x, y, st, _mw) in enumerate(rows)
        ]
        far = EnergyPlace("far", -100.0, 0.0, None, 1e6, "US-TX")  # the Pacific: nothing there
        got = await energy.PgEnergyDb(conn).lookup([*places, far], [EnergyCategory.solar_pv])
        for i, r in enumerate(rows):
            assert got[str(i)].asset_id == r[0]
            assert got[str(i)].capacity_mw == round(r[5], 3)
        assert "far" not in got
        # the SQL estimator is the same function as the Python one
        for area, st, outline in [(400_000.0, "MA", "detected"), (2.5e6, "TX", "osm"), (50_000.0, None, "registry")]:
            cur = await conn.execute("SELECT energy_solar_mw(%s, %s, 'fixed', 2022, %s)", (area, st, outline))
            row = await cur.fetchone()
            assert row is not None
            assert math.isclose(
                row[0], estimate_solar_mw(area, st, build_year=2022, outline=outline) or 0, rel_tol=1e-9
            )
