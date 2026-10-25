-- Do partial expression indexes on frequent keys help? (run as osm_admin on eg-geo; docs/ms2/logs/geo-key-indexes.txt)
-- osm_find sends k=v as tags @> '{"k": "v"}' (served by the GIN jsonb_path_ops index) and a bare key k / k=* as
-- tags ? 'k', which jsonb_path_ops cannot answer. Measure a key-only and a k=v query on osm_polygons in US-MA
-- before and after an index on (tags->>'leisure') WHERE tags ? 'leisure'.
\timing on
SET max_parallel_workers_per_gather = 4;
\echo '--- before: key only (leisure) in the MA bbox'
EXPLAIN (ANALYZE, BUFFERS, COSTS false, SUMMARY true)
SELECT count(*) FROM osm_polygons
WHERE tags ? 'leisure' AND geom && ST_MakeEnvelope(-73.51, 41.24, -69.93, 42.89, 4326);
\echo '--- before: k=v (leisure=golf_course) in the MA bbox'
EXPLAIN (ANALYZE, BUFFERS, COSTS false, SUMMARY true)
SELECT count(*) FROM osm_polygons
WHERE tags @> '{"leisure": "golf_course"}' AND geom && ST_MakeEnvelope(-73.51, 41.24, -69.93, 42.89, 4326);

\echo '--- build the partial expression index'
SET maintenance_work_mem = '2GB';
CREATE INDEX osm_polygons_leisure_x ON osm_polygons ((tags ->> 'leisure')) WHERE tags ? 'leisure';
ANALYZE osm_polygons;
SELECT pg_size_pretty(pg_relation_size('osm_polygons_leisure_x')) AS index_size;

\echo '--- after: key only (leisure) in the MA bbox'
EXPLAIN (ANALYZE, BUFFERS, COSTS false, SUMMARY true)
SELECT count(*) FROM osm_polygons
WHERE tags ? 'leisure' AND geom && ST_MakeEnvelope(-73.51, 41.24, -69.93, 42.89, 4326);
\echo '--- after: k=v (leisure=golf_course) in the MA bbox'
EXPLAIN (ANALYZE, BUFFERS, COSTS false, SUMMARY true)
SELECT count(*) FROM osm_polygons
WHERE tags @> '{"leisure": "golf_course"}' AND geom && ST_MakeEnvelope(-73.51, 41.24, -69.93, 42.89, 4326);
