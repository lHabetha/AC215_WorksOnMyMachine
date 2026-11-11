"""The quality benchmark's queries (D37): 20 new searches plus 3 "All x in y" recall queries, each with the OSM truth it
is scored against.

    uv run python -u scripts/bench.py run https://luka.earthgrep.com --email ... --prompts bench_queries [--core]
    uv run python scripts/bench.py truth            # on the lab VM: builds scripts/truth/ from PostGIS

Every query is its own chat (one message, kind results). TRUTH gives the region and tags whose OSM objects are the
truth (scripts/truth/<name>.geojson.gz, frozen with manifest.json); CORE is the cheap subset for iteration (8 queries
x 2 repeats is about $2.5). US and EU regions, the documented weak cases (solar in Texas, airports, campgrounds,
quarries, military), the high-security case (nuclear plants in France, national orthophotos) and three recall queries
(`all_*`: the same truth as the base query, the agent asked for every match, so up to 500 results). Tags follow
earthgrep_tools.__main__ CONCEPTS and scope_osm THEMES; feature counts are in the manifest once built.
"""

import os
import sys

from earthgrep.agent_schemas import FinalKind
from earthgrep_agents.v2.evals.quality import TruthSpec
from earthgrep_agents.v2.evals.rules import Expect

sys.path.insert(0, os.path.dirname(__file__))
from live_prompts import Prompt

MILITARY = ("landuse=military", "military=base|airfield|range|training_area|danger_area")
SOLAR = ("power=plant,plant:source=solar",)

# name, text, region, tag filters, min_area_m2, match_m
QUERIES: list[tuple[str, str, str, tuple[str, ...], float, float]] = [
    ("golf_ma", "golf courses in Massachusetts", "US-MA", ("leisure=golf_course",), 50_000, 150),
    ("golf_fr_idf", "golf courses in Île-de-France", "FR-IDF", ("leisure=golf_course",), 50_000, 150),
    ("solar_ma", "solar farms in Massachusetts", "US-MA", SOLAR, 10_000, 150),
    ("solar_tx", "solar farms in Texas", "US-TX", SOLAR, 10_000, 150),
    ("solar_es_ext", "solar farms in Extremadura, Spain", "ES-Extremadura", SOLAR, 50_000, 150),
    ("airports_co", "airports in Colorado", "US-CO", ("aeroway=aerodrome",), 100_000, 150),
    ("airports_fr_bre", "airports in Brittany, France", "FR-BRE", ("aeroway=aerodrome",), 100_000, 150),
    ("camp_vt", "campgrounds in Vermont", "US-VT", ("tourism=camp_site",), 0, 300),
    ("camp_fr_cvl", "campgrounds in Centre-Val de Loire, France", "FR-CVL", ("tourism=camp_site",), 0, 300),
    ("quarry_vt", "quarries in Vermont", "US-VT", ("landuse=quarry",), 10_000, 150),
    ("quarry_es_gal", "quarries in Galicia, Spain", "ES-Galicia", ("landuse=quarry",), 10_000, 150),
    ("nuclear_fr", "nuclear power plants in France", "FR", ("power=plant,plant:source=nuclear",), 0, 150),
    ("military_nv", "military bases in Nevada", "US-NV", MILITARY, 100_000, 150),
    ("military_fr_ges", "military sites in Grand Est, France", "FR-GES", MILITARY, 100_000, 150),
    ("cemetery_ri", "cemeteries in Rhode Island", "US-RI", ("landuse=cemetery",), 5_000, 150),
    ("landfill_oh", "landfills in Ohio", "US-OH", ("landuse=landfill",), 20_000, 150),
    ("marina_ma", "marinas in Massachusetts", "US-MA", ("leisure=marina",), 0, 300),
    ("prison_tx", "prisons in Texas", "US-TX", ("amenity=prison",), 20_000, 150),
    ("wastewater_nj", "wastewater treatment plants in New Jersey", "US-NJ", ("man_made=wastewater_plant",), 5_000, 150),
    ("datacenter_va", "data centers in Virginia", "US-VA", ("building=data_center", "telecom=data_center"), 2_000, 150),
    # Recall queries (Luca, 10 Nov): "All x in y" asks the agent for every match, so it raises potential_results to
    # its maximum of 500 (set_scope); the base query asks for the default 100. Same truth as the base query, on the
    # concepts whose search works (baseline precision >= 0.74) and whose truth fits in 500 results.
    ("all_golf_ma", "All golf courses in Massachusetts", "US-MA", ("leisure=golf_course",), 50_000, 150),
    ("all_solar_es_ext", "All solar farms in Extremadura, Spain", "ES-Extremadura", SOLAR, 50_000, 150),
    ("all_cemetery_ri", "All cemeteries in Rhode Island", "US-RI", ("landuse=cemetery",), 5_000, 150),
]  # fmt: skip

CORE = frozenset(
    {"golf_ma", "solar_ma", "airports_co", "camp_vt", "quarry_vt", "nuclear_fr", "military_nv", "wastewater_nj"}
)

PROMPTS = [Prompt(name, name, text, Expect(kind=FinalKind.results, shown_min=1)) for name, text, *_ in QUERIES]
TRUTH = {name: TruthSpec(region, tags, min_area, match) for name, _, region, tags, min_area, match in QUERIES}
