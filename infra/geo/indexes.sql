-- GIN indexes on the tags of the three osm2pgsql tables (infra/geo/import.sh phase `indexes`, src/tools/tests/postgis_ri.sh).
-- jsonb_path_ops answers containment, tags @> '{"leisure": "golf_course"}', which is what osm_find sends for k=v.
-- PostgreSQL 18 builds GIN indexes in parallel.
\timing on
SET maintenance_work_mem = '6GB';
SET max_parallel_maintenance_workers = 6;
CREATE INDEX IF NOT EXISTS osm_polygons_tags_gin ON osm_polygons USING gin (tags jsonb_path_ops);
CREATE INDEX IF NOT EXISTS osm_points_tags_gin ON osm_points USING gin (tags jsonb_path_ops);
CREATE INDEX IF NOT EXISTS osm_lines_tags_gin ON osm_lines USING gin (tags jsonb_path_ops);

-- Partial expression indexes on frequent keys: a bare key (`leisure`, `power=*`) becomes tags ? 'k', which the
-- jsonb_path_ops GIN cannot answer. Measured on eg-geo (docs/ms2/logs/geo-key-indexes.txt): key-only `leisure` in
-- the MA bbox 86.7 s -> 0.70 s with a 13 MB index; k=v queries are unchanged (GIN).
DO $$
DECLARE
  t text;
  k text;
BEGIN
  FOREACH t IN ARRAY ARRAY['osm_polygons', 'osm_points', 'osm_lines'] LOOP
    FOREACH k IN ARRAY ARRAY['leisure', 'landuse', 'amenity', 'power', 'man_made', 'natural', 'building'] LOOP
      EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON %I ((tags ->> %L)) WHERE tags ? %L', t || '_' || k || '_x', t, k, k);
    END LOOP;
  END LOOP;
END
$$;
