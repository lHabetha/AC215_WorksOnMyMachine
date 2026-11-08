"""Truth builder (evals/truth_osm.py) against the local Rhode Island PostGIS (marker `postgis`, see
src/tools/tests/test_osm_pg.py); everything else about truth files is in test_v2_quality.py."""

import asyncio
import os

import pytest

from earthgrep_agents.v2.evals.quality import TruthSpec
from earthgrep_agents.v2.evals.truth_osm import fetch_truth, import_date

DSN = os.environ.get("EARTHGREP_TEST_OSM_DSN")
needs_db = pytest.mark.skipif(not DSN, reason="set EARTHGREP_TEST_OSM_DSN (src/tools/tests/postgis_ri.sh)")


@pytest.mark.postgis
@needs_db
def test_fetch_truth_returns_every_match():
    from earthgrep_tools import osm_find
    from earthgrep_tools.cache import Cache
    from earthgrep_tools.context import ToolContext
    from earthgrep_tools.settings import ToolSettings

    assert DSN is not None
    spec = TruthSpec("US-RI", ("leisure=golf_course",), min_area_m2=50_000)
    feats = fetch_truth(DSN, spec)
    settings = ToolSettings(_env_file=None, redis_url=None, osm_backend="postgis", osm_dsn=DSN)
    ctx = ToolContext(settings, cache=Cache(None))
    found = asyncio.run(osm_find(list(spec.tags), region="US-RI", limit=500, ctx=ctx))
    assert len(feats) == found.total > 0
    assert all(f["id"][0] in "WRN" and f["id"][1:].isdigit() for f in feats)
    polygons = [f for f in feats if f["geometry"]["type"] == "Polygon"]
    assert all(sum(len(r) for r in f["geometry"]["coordinates"]) <= 50 for f in polygons)
    assert all(f["properties"]["small"] == ((f["properties"]["area_m2"] or 0) < 50_000) for f in feats)
    when = import_date(DSN)
    assert when is None or len(when) >= 10
