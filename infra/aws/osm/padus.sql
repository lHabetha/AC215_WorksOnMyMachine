-- PAD-US (USGS Protected Areas Database of the United States, public domain) for set_polygon: US public land by
-- manager, owner and designation (NPS, USFS, BLM, wilderness, ...). padus.sh loads the Combined feature class into
-- scopes_build.padus_src (ogr2ogr PGDump, field names lower-cased); this file shapes it and swaps it into public.
-- Runbook: infra/aws/osm/README.md, "Scope tables and PAD-US".
--   padus        one row per PAD-US record (the Combined layer overlaps itself: fee, easement, designation and
--                proclamation records of the same land are separate rows, told apart by feat_class; the resolver
--                unions them). Read by earthgrep_tools.scope_osm (PADUS_TABLE / PADUS_COLUMNS): unit_nm, des_tp,
--                mang_name, state_nm, geom (EPSG:4326). state_nm holds two-letter codes ("UT"), not state names.
-- Field meanings: https://www.usgs.gov/programs/gap-analysis-project/science/pad-us-data-manual (Des_Tp "NP" =
-- national park, "NF" = national forest, "WA" = wilderness area; Mang_Name "NPS", "USFS", "BLM", ...).
\set ON_ERROR_STOP 1
\timing on
\if :{?mwm}
\else
  \set mwm 2GB
\endif
\if :{?padus_version}
\else
  \set padus_version unknown
\endif
SET maintenance_work_mem = :'mwm';
SET statement_timeout = 0;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE scopes_build.padus AS
SELECT row_number() OVER ()::integer AS id,
       featclass AS feat_class, category, own_type, own_name, mang_type, mang_name, des_tp, unit_nm, loc_nm,
       state_nm, gap_sts, iucn_cat, pub_access, gis_acres::double precision AS gis_acres,
       :'padus_version'::text AS version,
       ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Force2D(geom)), 3))::geometry(MultiPolygon, 4326) AS geom
FROM scopes_build.padus_src
WHERE geom IS NOT NULL;
DROP TABLE scopes_build.padus_src;
DELETE FROM scopes_build.padus WHERE ST_IsEmpty(geom);
ALTER TABLE scopes_build.padus ADD PRIMARY KEY (id);
CREATE INDEX padus_geom ON scopes_build.padus USING gist (geom);
CREATE INDEX padus_des_tp ON scopes_build.padus (des_tp);
CREATE INDEX padus_mang_name ON scopes_build.padus (mang_name);
CREATE INDEX padus_own_name ON scopes_build.padus (own_name);
CREATE INDEX padus_state ON scopes_build.padus (state_nm);
-- scope_osm.padus_sql matches names with unit_nm ILIKE '%name%': a trigram index on the bare column serves ILIKE.
CREATE INDEX padus_unit_trgm ON scopes_build.padus USING gin (unit_nm gin_trgm_ops);
ANALYZE scopes_build.padus;

BEGIN;
SET LOCAL lock_timeout = '5min';
DROP TABLE IF EXISTS public.padus;
ALTER TABLE scopes_build.padus SET SCHEMA public;
GRANT SELECT ON public.padus TO osm_reader;
COMMENT ON TABLE public.padus IS 'USGS PAD-US (public domain), loaded by infra/aws/osm/padus.sh';
COMMIT;

SELECT feat_class, count(*) FROM public.padus GROUP BY 1 ORDER BY 2 DESC;
SELECT des_tp, count(*) FROM public.padus WHERE des_tp IN ('NP', 'NF', 'WA', 'NWR', 'NM', 'SP') GROUP BY 1 ORDER BY 1;
SELECT 'padus' AS t, count(*), pg_size_pretty(pg_total_relation_size('public.padus')) FROM public.padus;
