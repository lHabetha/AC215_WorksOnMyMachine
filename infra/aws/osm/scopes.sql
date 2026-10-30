-- Scope helpers for set_polygon (search agent v2, package P23), read by earthgrep_tools.scope_osm (P24) as osm_reader.
-- Runbook: infra/aws/osm/README.md, "Scope tables and PAD-US".
--
--   regions_parts   the 590 index regions cut into pieces of at most 256 vertices (ST_Subdivide), with region id and
--                   country: "does this OSM area touch region X / country Y" as a GiST join on small pieces instead
--                   of ST_Intersects against a whole state or country outline (thousands of vertices each).
--
-- The theme and admin lookups themselves run on osm_polygons through the tags GIN (jsonb_path_ops, k=v containment)
-- and the partial key indexes (indexes.sql, incl. boundary, military, place since P23).
--
-- Idempotent and safe on the live database: built in schema scopes_build, swapped into public in one short
-- transaction (readers see the old table or the new one). Takes a minute or two: regions has 590 rows.
\set ON_ERROR_STOP 1
\timing on
SET statement_timeout = 0;

DROP SCHEMA IF EXISTS scopes_build CASCADE;
CREATE SCHEMA scopes_build;

CREATE TABLE scopes_build.regions_parts AS
SELECT r.id AS region, r.country, ST_Multi(ST_CollectionExtract(p.geom, 3))::geometry(MultiPolygon, 4326) AS geom
FROM public.regions r, ST_Subdivide(r.geom, 256) AS p(geom)
WHERE NOT ST_IsEmpty(ST_CollectionExtract(p.geom, 3));
CREATE INDEX regions_parts_geom ON scopes_build.regions_parts USING gist (geom);
CREATE INDEX regions_parts_region ON scopes_build.regions_parts (region);
CREATE INDEX regions_parts_country ON scopes_build.regions_parts (country);
ANALYZE scopes_build.regions_parts;

BEGIN;
SET LOCAL lock_timeout = '5min';
DROP TABLE IF EXISTS public.regions_parts;
ALTER TABLE scopes_build.regions_parts SET SCHEMA public;
GRANT SELECT ON public.regions_parts TO osm_reader;
COMMIT;
DROP SCHEMA scopes_build;

SELECT 'regions_parts' AS t, count(*) AS rows, count(DISTINCT region) AS regions,
       pg_size_pretty(pg_total_relation_size('public.regions_parts')) AS size
FROM public.regions_parts;
