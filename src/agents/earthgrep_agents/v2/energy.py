"""show's energy filter: capacity and build year for results that show US power plants (docs/ms5/energy-capacity.md).

Only runs when the agent calls `show` with `energy`; every other show, search and check is unchanged. One database
query per show (earthgrep_tools.energy, the OSM database's energy_query table). Each result gets the facts of the
asset it shows: registry (EIA-860M) or OSM capacity and the build year, or for solar a footprint estimate with its
80 % range. A change round ("built since 2018") gives the years between which an unregistered place was built.

Filtering: a result passes min_mw / max_mw when its capacity is known (estimates count unless include_estimates is
false) and fits; built_after / built_before when its build year is known, or its change-round years fit. Results
whose capacity or year is unknown are hidden by a filter that needs them, and the counts say how many.
"""

from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

from earthgrep.agent_schemas import EnergyCategory, EnergyFacts, Place, ResultItem, Round
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.schemas import EnergyFilter
from earthgrep_tools.energy import EnergyDb, EnergyPlace, EnergyUnavailable, FakeEnergyDb, PgEnergyDb, facts_for

log = get_logger("agents")
EnergyDbFactory = Callable[[], AbstractAsyncContextManager[EnergyDb]]
C = EnergyCategory
# The model names coarse kinds (EnergyFilter.kinds); the tables use the finer EIA-based categories.
KIND_CATEGORIES: dict[str, tuple[EnergyCategory, ...]] = {
    "solar": (C.solar_pv, C.solar_thermal),
    "wind": (C.wind_onshore, C.wind_offshore),
    "battery": (C.battery, C.storage_other),
    "hydro": (C.hydro, C.pumped_storage),
    "nuclear": (C.nuclear,),
    "coal": (C.coal,),
    "gas": (C.gas_combined_cycle, C.gas_turbine, C.gas_engine, C.gas_steam, C.gas_other),
    "oil": (C.petroleum,),
    "geothermal": (C.geothermal,),
    "bio": (C.biomass, C.waste_to_energy, C.landfill_gas),
}


def categories(flt: EnergyFilter) -> list[EnergyCategory]:
    """The table categories of the filter's kinds, in the order asked (the first kind wins ties)."""
    return list(dict.fromkeys(c for k in flt.kinds for c in KIND_CATEGORIES[k]))


@asynccontextmanager
async def energy_db() -> AsyncGenerator[EnergyDb]:
    """The OSM database of earthgrep_tools' settings (EARTHGREP_OSM_DSN, role osm_reader), short statement timeout."""
    import psycopg

    from earthgrep_tools.context import resolve

    s = resolve(None).settings
    if s.osm_dsn is None or not s.osm_dsn.get_secret_value():
        raise EnergyUnavailable("no OSM database configured")
    try:
        conn = await psycopg.AsyncConnection.connect(
            s.osm_dsn.get_secret_value(), connect_timeout=s.osm_pg_connect_timeout_s, autocommit=True,
            options=f"-c statement_timeout={int(1000 * s.energy_pg_timeout_s)}",
        )  # fmt: skip
    except psycopg.Error as e:
        raise EnergyUnavailable(f"OSM database unreachable: {str(e).strip()[:120]}") from e
    async with conn:
        yield PgEnergyDb(conn)


@asynccontextmanager
async def fake_energy_db() -> AsyncGenerator[EnergyDb]:
    """EARTHGREP_FAKES: no registry, solar estimates from the footprint only."""
    yield FakeEnergyDb()


def built_years(rnd: Round) -> tuple[int, int] | None:
    """A change round that found what the thing became ('gained', year_from -> year): built in those years."""
    if rnd.year_from is None or rnd.change is None or rnd.change.direction != "gained":
        return None
    return rnd.year_from, rnd.year


def with_years(f: EnergyFacts | None, years: tuple[int, int] | None) -> EnergyFacts | None:
    if f is None or f.first_year is not None or years is None:
        return f
    return f.model_copy(update={"built_from": years[0], "built_to": years[1]})


def passes(f: EnergyFacts | None, flt: EnergyFilter) -> tuple[bool, str | None]:
    """Whether a result's facts fit the filter, and why not ('unknown_capacity', 'unknown_year', 'outside')."""
    if flt.min_mw is not None or flt.max_mw is not None:
        mw = None if f is None or (f.estimate and not flt.include_estimates) else f.capacity_mw
        if mw is None:
            return False, "unknown_capacity"
        if (flt.min_mw is not None and mw <= flt.min_mw) or (flt.max_mw is not None and mw >= flt.max_mw):
            return False, "outside"
    if flt.built_after is not None or flt.built_before is not None:
        if f is not None and f.first_year is not None:  # registry year: strict
            after_ok = flt.built_after is None or f.first_year > flt.built_after
            before_ok = flt.built_before is None or f.first_year < flt.built_before
        elif f is not None and f.built_from is not None and f.built_to is not None:
            # change round "since 2020" (not the thing in 2020, the thing in 2025) counts as built after 2020
            after_ok = flt.built_after is None or f.built_from >= flt.built_after
            before_ok = flt.built_before is None or f.built_to < flt.built_before
        else:
            return False, "unknown_year"
        if not (after_ok and before_ok):
            return False, "outside"
    return True, None


def describe(flt: EnergyFilter) -> str:
    parts = []
    if flt.min_mw is not None:
        parts.append(f"> {flt.min_mw:g} MW")
    if flt.max_mw is not None:
        parts.append(f"< {flt.max_mw:g} MW")
    if flt.built_after is not None:
        parts.append(f"built after {flt.built_after}")
    if flt.built_before is not None:
        parts.append(f"built before {flt.built_before}")
    return ", ".join(parts) or "capacities only"


class EnergyView:
    """The round's items with energy facts attached, the ones that pass the filter, counts and a note."""

    def __init__(self, items: list[ResultItem], kept: list[ResultItem], counts: dict[str, int], note: str,
                 warning: str | None = None) -> None:  # fmt: skip
        self.items, self.kept, self.counts, self.note, self.warning = items, kept, counts, note, warning


async def apply_energy(
    items: list[ResultItem], places: dict[Any, Place], rnd: Round, flt: EnergyFilter, factory: EnergyDbFactory
) -> EnergyView:
    """Look up every item's asset (one query), attach the facts, keep the items that pass `flt`."""
    eplaces: Sequence[EnergyPlace] = [
        EnergyPlace(key=str(it.place_id), lon=it.lon, lat=it.lat, geometry=it.geometry, area_m2=it.area_m2,
                    region=it.region or (places[it.place_id].region if it.place_id in places else None))
        for it in items
    ]  # fmt: skip
    warning = None
    try:
        async with factory() as db:
            facts = await facts_for(db, eplaces, categories(flt))
    except EnergyUnavailable as e:
        log.warning("v2 show energy lookup failed", extra={"error": str(e)})
        warning = f"capacity data unavailable ({e}); results shown without capacities"
        facts = {}
    years = built_years(rnd)
    out: list[ResultItem] = []
    kept: list[ResultItem] = []
    counts = {"registry": 0, "estimated": 0, "unknown": 0, "kept": 0, "hidden": 0}
    for it in items:
        f = with_years(facts.get(str(it.place_id)), years)
        it2 = it.model_copy(update={"energy": f}) if f is not None else it
        out.append(it2)
        counts["unknown" if f is None else "estimated" if f.estimate else "registry"] += 1
        ok, _ = passes(f, flt) if warning is None else (True, None)
        if ok:
            kept.append(it2)
    counts["kept"], counts["hidden"] = len(kept), len(items) - len(kept)
    note = (
        f"energy ({describe(flt)}): {counts['kept']} of {len(items)} kept; {counts['registry']} matched a plant "
        f"(EIA/OSM), {counts['estimated']} estimated from the footprint, {counts['unknown']} without data"
    )
    return EnergyView(out, kept, counts, note, warning)
