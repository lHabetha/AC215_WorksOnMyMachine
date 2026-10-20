-- GIN indexes on the tags of the three osm2pgsql tables (infra/geo/import.sh phase `indexes`, src/tools/tests/postgis_ri.sh).
-- jsonb_path_ops answers containment, tags @> '{"leisure": "golf_course"}', which is what osm_find sends for k=v.
-- PostgreSQL 18 builds GIN indexes in parallel.
\timing on
SET maintenance_work_mem = '6GB';
SET max_parallel_maintenance_workers = 6;
CREATE INDEX IF NOT EXISTS osm_polygons_tags_gin ON osm_polygons USING gin (tags jsonb_path_ops);
CREATE INDEX IF NOT EXISTS osm_points_tags_gin ON osm_points USING gin (tags jsonb_path_ops);
CREATE INDEX IF NOT EXISTS osm_lines_tags_gin ON osm_lines USING gin (tags jsonb_path_ops);
