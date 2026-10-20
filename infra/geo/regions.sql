-- regions: Census 2024 states (cb_2024_us_state_5m, loaded by ogr2ogr into regions_census first; infra/geo/import.sh
-- phase `regions`, src/tools/tests/postgis_ri.sh). The same 1:5,000,000 file the cluster index shards by.
BEGIN;
DROP TABLE IF EXISTS regions;
CREATE TABLE regions (
  id text PRIMARY KEY,                -- "US-MA"
  name text NOT NULL,
  searchable boolean NOT NULL,        -- has a shard in the cluster index (CONUS + DC)
  geom geometry(MultiPolygon, 4326) NOT NULL
);
INSERT INTO regions
SELECT 'US-' || stusps, name, stusps NOT IN ('AK', 'HI', 'PR', 'VI', 'GU', 'MP', 'AS'), ST_Multi(geom)
FROM regions_census;
CREATE INDEX regions_geom ON regions USING gist (geom);
DROP TABLE regions_census;
COMMIT;
SELECT count(*) AS regions, count(*) FILTER (WHERE searchable) AS searchable FROM regions;
