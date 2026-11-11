"""Frozen OSM truth for the quality benchmark (quality.py, D35): every object matching a TruthSpec in the team's
PostGIS database, as GeoJSON features. Runs where the database is reachable (the lab VM, EARTHGREP_OSM_DSN);
`scripts/bench.py truth` calls it and writes scripts/truth/<query>.geojson.gz plus manifest.json.

Reuses the osm_find PostGIS translation (earthgrep_tools.osm_pg): candidates_sql without counting has no sampling,
so with a large cap it returns every match; details_sql gives tags, outline and area_m2 per chunk of ids.
"""

from collections import defaultdict
from typing import Any

from earthgrep_agents.v2.evals.quality import TruthSpec

CHUNK = 500
VERTICES = 50


def _round_geom(g: Any) -> Any:
    if isinstance(g, (list, tuple)):
        return [_round_geom(x) for x in g]
    return round(g, 6) if isinstance(g, float) else g


def fetch_truth(dsn: str, spec: TruthSpec, cap: int = 200_000, timeout_s: float = 55.0) -> list[dict[str, Any]]:
    """All objects of spec.tags whose centre lies in spec.region. Raises ValueError when there are more than cap."""
    import psycopg
    import shapely
    from shapely.geometry import mapping

    from earthgrep_tools.osm import parse_conditions, resolve_area, simplify_to
    from earthgrep_tools.osm_pg import TABLES, candidates_sql, details_sql, probe_ok, probe_sql

    conds = [parse_conditions(t) for t in spec.tags]
    notes: list[str] = []
    area, keep, box = resolve_area(spec.region, None, notes)
    features: list[dict[str, Any]] = []
    with psycopg.connect(dsn, autocommit=True, options=f"-c statement_timeout={int(1000 * timeout_s)}") as conn:
        tag_first = False
        if probe_ok(conds):  # rare tags: test the area without the geometry index (osm_pg module docstring)
            conn.execute("SET enable_seqscan = off")
            counts = [int((conn.execute(probe_sql(t, conds, 100_000)).fetchone() or (0,))[0]) for t, _ in TABLES]
            tag_first = max(counts) <= 100_000
            conn.execute("RESET enable_seqscan")
        rows = conn.execute(
            candidates_sql(conds, area, keep, box, "", cap, count=False, tag_first=tag_first)
        ).fetchall()
        if len(rows) > cap:
            raise ValueError(f"more than {cap} matches for {spec}")
        ids: dict[str, list[tuple[str, int]]] = defaultdict(list)
        centres: dict[tuple[str, int], tuple[float, float]] = {}
        for kind, t, i, x, y, _ in rows:
            ids[kind].append((t, int(i)))
            centres[(t, int(i))] = (float(x), float(y))
        for table, kind in TABLES:
            mine = sorted(ids.get(kind, []))
            for k in range(0, len(mine), CHUNK):
                for t, i, tags, wkb, a in conn.execute(details_sql(table, mine[k : k + CHUNK])).fetchall():
                    lon, lat = centres[(t, int(i))]
                    geom = shapely.from_wkb(bytes(wkb)) if wkb is not None else None
                    g = (
                        mapping(simplify_to(geom, VERTICES))
                        if geom is not None
                        else {"type": "Point", "coordinates": [lon, lat]}
                    )
                    area_m2 = round(float(a), 1) if a is not None else None
                    small = spec.min_area_m2 > 0 and (area_m2 is None or area_m2 < spec.min_area_m2)
                    features.append({
                        "type": "Feature",
                        "id": f"{t}{int(i)}",
                        "geometry": {"type": g["type"], "coordinates": _round_geom(g["coordinates"])},
                        "properties": {"lon": round(lon, 6), "lat": round(lat, 6), "area_m2": area_m2, "small": small,
                                       "name": (tags or {}).get("name")},
                    })  # fmt: skip
    features.sort(key=lambda f: str(f["id"]))
    return features


def import_date(dsn: str) -> str | None:
    """When the database was imported (osm2pgsql_properties), None when the role cannot read it."""
    import psycopg

    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            row = conn.execute("SELECT value FROM osm2pgsql_properties WHERE property = 'import_timestamp'").fetchone()
        return str(row[0]) if row else None
    except psycopg.Error:
        return None
