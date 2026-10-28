-- regions: the 590 region outlines the cluster index is sharded by (regions.parquet of the world build:
-- src/index/earthgrep_index/clusters/regionsets.py; US Census 1:5M states + geoBoundaries), loaded by ogr2ogr into
-- regions_src first (infra/aws/osm/build.sh phase `regions`). earthgrep_tools.osm_pg filters by id ("US-MA",
-- "DE-BY", "NL") and, for "CONUS", by `searchable`: kept to the 48 contiguous states + DC as in MS2, so a CONUS
-- query never picks up places in Canada or Mexico that lie inside the CONUS bbox.
BEGIN;
DROP TABLE IF EXISTS regions;
CREATE TABLE regions (
  id text PRIMARY KEY,                -- "US-MA", "DE-BY", "NL"
  name text NOT NULL,                 -- = id (regions.parquet has no names)
  country text NOT NULL,              -- ISO2
  searchable boolean NOT NULL,        -- CONUS: the 48 contiguous states + DC
  geom geometry(MultiPolygon, 4326) NOT NULL
);
INSERT INTO regions
SELECT region, region, country, country = 'US' AND region NOT IN ('US-AK', 'US-HI'), ST_Multi(ST_MakeValid(geom))
FROM regions_src;
CREATE INDEX regions_geom ON regions USING gist (geom);
DROP TABLE regions_src;
COMMIT;
SELECT count(*) AS regions, count(DISTINCT country) AS countries, count(*) FILTER (WHERE searchable) AS conus FROM regions;
