-- US energy assets with capacity (MW, MWh), build year and footprint, for capacity/year queries such as
-- "solar farms over 50 MW built after 2020". energy.sh loads energy_us.gpkg (energy_build.py; EIA-860M Oct 2026,
-- USPVDB v4.0, USWTDB V9.1, EIA-861M, all US public domain) into energy_build.*_src; this file joins OSM outlines
-- (public.osm_polygons, ODbL), adds estimates for unregistered OSM plants, and swaps the tables into public.
--   energy_assets       one row per EIA plant x category (operating, planned, retired). capacity from the registry.
--   energy_osm_extra    OSM power plants in the US that match no EIA asset (mostly < 1 MW): capacity from the OSM tag
--                       or, for solar, estimated from the outline (capacity_is_estimate = true, 80 % range).
--   energy_turbines     every USWTDB turbine (kW, rotor, hub height, year)
--   energy_state_totals rooftop solar and net-metered batteries per state (EIA-861M); totals only, never per home
--   energy_query        energy_assets + energy_osm_extra with one column set (a table with gist indexes, so the
--                       per-round lookup of the agent's show tool uses indexes): what the agent filters on
-- Functions: energy_solar_mw(area_m2, state, mounting, build_year), energy_wind_kw(rotor_m, hub_m),
--            energy_near(geom, radius_m) -> assets whose footprint intersects geom or whose point is within radius_m.
\set ON_ERROR_STOP 1
\timing on
\if :{?mwm}
\else
  \set mwm 2GB
\endif
\if :{?energy_version}
\else
  \set energy_version unknown
\endif
SET maintenance_work_mem = :'mwm';
SET statement_timeout = 0;
-- leftovers of an aborted run
DROP TABLE IF EXISTS energy_build.energy_query, energy_build.cand, energy_build.pick, energy_build.cat_source, energy_build.osm_plants, energy_build.osm_eia, energy_build.energy_assets,
  energy_build.energy_osm_extra, energy_build.energy_turbines, energy_build.energy_state_totals;

-- ---------- estimation functions (parameters: energy_estimation_params.json, fitted 11 Dec 2026) ----------
-- Solar: ln(MWac) = b0 + b1 ln(area_m2) + b2 single_axis + b3 dual_axis + b4 (year-2018)/5 + state offset.
-- 5-fold CV median error 19.3 % pooled, 17.0 % with state offsets (USPVDB footprints on the 40 m grid).
DROP FUNCTION IF EXISTS energy_solar_mw(double precision, text, text, integer);
-- outline: 'registry' (hand-drawn, USPVDB-like: no offset), 'osm' (OSM power=plant outlines are looser: x0.83,
-- calibrated on 3,727 EIA solar plants with an OSM outline, split-half median error 28.0 % -> 20.0 %), 'detected'
-- (machine-detected footprints; provisional x0.71 from the TransitionZero test: refit on Earthgrep detections).
CREATE OR REPLACE FUNCTION energy_solar_mw(area_m2 double precision, state text DEFAULT NULL,
                                           mounting text DEFAULT 'fixed', build_year integer DEFAULT 2018,
                                           outline text DEFAULT 'registry')
RETURNS double precision LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN area_m2 IS NULL OR area_m2 <= 0 THEN NULL ELSE exp(
    -8.8236 + 0.9164 * ln(area_m2)
    + CASE WHEN mounting ILIKE '%single%' THEN -0.1587 WHEN mounting ILIKE '%dual%' THEN -0.246 ELSE 0 END
    + 0.0836 * (coalesce(build_year, 2018) - 2018) / 5.0
    + CASE outline WHEN 'osm' THEN -0.186 WHEN 'detected' THEN -0.342 ELSE 0 END
    + coalesce((SELECT o FROM (VALUES ('AR',-0.1682),('AZ',0.0791),('CA',0.0735),('CO',-0.1366),('CT',0.1102),('FL',0.2333),('GA',-0.0258),('HI',0.305),('IL',-0.1751),('IN',0.0435),('KS',-0.2072),('MA',0.0378),('MD',0.0099),('ME',0.038),('MI',-0.1267),('MN',-0.2758),('MO',0.0864),('NC',0.0018),('NJ',0.2644),('NM',-0.1012),('NV',0.0661),('NY',-0.052),('OH',-0.0098),('OR',-0.0603),('PA',0.1021),('RI',0.099),('SC',-0.0839),('TN',-0.086),('TX',0.033),('UT',-0.0551),('VA',0.136),('VT',-0.2079),('WI',-0.0763)) v(s, o) WHERE v.s = state), 0)) END
$$;
COMMENT ON FUNCTION energy_solar_mw IS 'Solar MWac from footprint area; 80 % range = x0.675 .. x1.461';
-- Wind: ln(kW) = a0 + a1 ln(rotor_m) + a2 ln(hub_m); 9.6 % median error per turbine (USWTDB, 5-fold CV).
CREATE OR REPLACE FUNCTION energy_wind_kw(rotor_m double precision, hub_m double precision DEFAULT 90)
RETURNS double precision LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN rotor_m > 0 THEN exp(-0.0074 + 1.355 * ln(rotor_m) + 0.3145 * ln(coalesce(nullif(hub_m, 0), 90))) END
$$;

-- ---------- category -> OSM plant:source / generator:source values ----------
CREATE TABLE energy_build.cat_source (category text, src text);
INSERT INTO energy_build.cat_source VALUES
 ('solar_pv','solar'),('solar_thermal','solar'),('wind_onshore','wind'),('wind_offshore','wind'),('battery','battery'),
 ('storage_other','battery'),('pumped_storage','hydro'),('hydro','hydro'),('nuclear','nuclear'),('coal','coal'),
 ('gas_combined_cycle','gas'),('gas_turbine','gas'),('gas_engine','gas'),('gas_steam','gas'),('gas_other','gas'),
 ('petroleum','oil'),('petroleum','diesel'),('geothermal','geothermal'),('biomass','biomass'),('waste_to_energy','waste'),
 ('landfill_gas','biogas'),('landfill_gas','gas');

-- ---------- OSM power plants (outlines) in the US ----------
CREATE TABLE energy_build.osm_plants AS
SELECT p.osm_type, p.osm_id, p.name, p.tags, p.area_m2, p.geom,
       lower(coalesce(p.tags->>'plant:source', p.tags->>'generator:source')) AS src,
       p.tags->>'ref:US:EIA' AS eia_ref,
       p.tags->>'plant:output:electricity' AS output_tag,
       substring(p.tags->>'start_date' from '^(\d{4})')::integer AS start_year
FROM osm_polygons p
-- tags ? 'power' + tags->>'power' match the partial index osm_polygons_power_x (infra/geo/indexes.sql): osm_polygons
-- is the whole planet (218 GB, 465 M rows on eg-data). No bbox filter: the US extent spans the antimeridian (Aleutians),
-- so it covers nearly the whole northern hemisphere and made the planner scan the table (> 45 min on 14 Dec 2026).
-- Non-US plants are dropped below when no US state contains them.
WHERE p.tags ? 'power' AND p.tags->>'power' IN ('plant', 'generator')
  AND (p.tags->>'power' = 'plant' OR (p.tags ? 'generator:source' AND p.area_m2 >= 2000));
CREATE INDEX ON energy_build.osm_plants USING gist (geom);
-- MW from "5 MW", "500 kW", "1.2 GW", "5MWp"; "yes" and the like give NULL.
ALTER TABLE energy_build.osm_plants ADD COLUMN osm_capacity_mw double precision;
UPDATE energy_build.osm_plants SET osm_capacity_mw =
  CASE WHEN output_tag ~* '^\s*[0-9.]+\s*gw' THEN substring(output_tag from '([0-9.]+)')::double precision * 1000
       WHEN output_tag ~* '^\s*[0-9.]+\s*mw' THEN substring(output_tag from '([0-9.]+)')::double precision
       WHEN output_tag ~* '^\s*[0-9.]+\s*kw' THEN substring(output_tag from '([0-9.]+)')::double precision / 1000
       WHEN output_tag ~* '^\s*[0-9.]+\s*w\s*$' THEN substring(output_tag from '([0-9.]+)')::double precision / 1e6 END
WHERE output_tag ~ '[0-9]' AND output_tag ~ '^\s*[0-9.]+\s*[A-Za-z]';
ALTER TABLE energy_build.osm_plants ADD COLUMN state text;
UPDATE energy_build.osm_plants o SET state = substring(r.id from 4)
FROM regions r WHERE r.country = 'US' AND ST_Intersects(r.geom, ST_PointOnSurface(o.geom));
DELETE FROM energy_build.osm_plants WHERE state IS NULL;

-- ---------- assets ----------
CREATE TABLE energy_build.energy_assets AS
SELECT a.*, a.geom::geometry(Point, 4326) AS geom_point,
       NULL::geometry(MultiPolygon, 4326) AS geom_footprint, NULL::text AS footprint_source, NULL::text AS osm_ref,
       NULL::double precision AS osm_capacity_mw
FROM energy_build.assets_src a;
ALTER TABLE energy_build.energy_assets DROP COLUMN geom;
UPDATE energy_build.energy_assets SET geom_point = NULL WHERE geom_point IS NOT NULL AND (ST_IsEmpty(geom_point) OR NOT ST_X(geom_point) BETWEEN -180 AND 180 OR NOT ST_Y(geom_point) BETWEEN -90 AND 90);
CREATE INDEX energy_assets_point ON energy_build.energy_assets USING gist (geom_point);
-- 1) USPVDB outlines and turbine hulls (from the package)
UPDATE energy_build.energy_assets e SET geom_footprint = ST_Multi(ST_MakeValid(f.geom)), footprint_source = f.footprint_source
FROM energy_build.footprints_src f WHERE f.asset_id = e.asset_id;
-- 2) OSM outline tagged with this plant's EIA id (ref:US:EIA may hold several ids separated by ';')
CREATE TABLE energy_build.osm_eia AS
SELECT DISTINCT ON (o.osm_type, o.osm_id, ref) o.osm_type, o.osm_id, ref::integer AS eia_plant_id, o.src, o.geom, o.osm_capacity_mw
FROM energy_build.osm_plants o, regexp_split_to_table(o.eia_ref, '\s*;\s*') AS ref
WHERE o.eia_ref IS NOT NULL AND ref ~ '^\d+$';
UPDATE energy_build.energy_assets e
SET geom_footprint = m.geom, footprint_source = 'OSM ref:US:EIA', osm_ref = m.osm_type || m.osm_id, osm_capacity_mw = m.osm_capacity_mw
FROM (SELECT DISTINCT ON (e2.asset_id) e2.asset_id, x.osm_type, x.osm_id, x.geom, x.osm_capacity_mw
      FROM energy_build.energy_assets e2 JOIN energy_build.osm_eia x ON x.eia_plant_id = e2.eia_plant_id
      LEFT JOIN energy_build.cat_source c ON c.category = e2.category
      WHERE e2.geom_footprint IS NULL
      ORDER BY e2.asset_id, (x.src IS NOT DISTINCT FROM c.src) DESC, ST_Area(x.geom::geography) DESC) m
WHERE m.asset_id = e.asset_id;
-- 3) OSM outline of the same source within 300 m of the EIA point (EIA points sit a median 202 m off the site)
UPDATE energy_build.energy_assets e
SET geom_footprint = m.geom, footprint_source = 'OSM within 300 m', osm_ref = m.osm_type || m.osm_id, osm_capacity_mw = m.osm_capacity_mw
FROM (SELECT DISTINCT ON (e2.asset_id) e2.asset_id, o.osm_type, o.osm_id, o.geom, o.osm_capacity_mw
      FROM energy_build.energy_assets e2
      JOIN energy_build.cat_source c ON c.category = e2.category
      JOIN energy_build.osm_plants o ON o.src = c.src AND o.geom && ST_Expand(e2.geom_point, 0.05) AND ST_DWithin(o.geom::geography, e2.geom_point::geography, 300)
      WHERE e2.geom_footprint IS NULL AND e2.geom_point IS NOT NULL AND e2.status = 'operating'
      ORDER BY e2.asset_id, ST_Distance(o.geom::geography, e2.geom_point::geography), o.area_m2 DESC) m
WHERE m.asset_id = e.asset_id;
-- 4) solar / wind / battery outlines up to 2 km away (new and under-construction plants: EIA points of 2025-26 builds
--    are often 0.5-1.5 km off), only when the outline's size fits the registry MW (solar: estimate within x0.33..x3).
--    Each outline goes to at most one asset (closest pair first).
CREATE TABLE energy_build.cand AS
SELECT e.asset_id, o.osm_type, o.osm_id, o.geom, o.osm_capacity_mw, ST_Distance(o.geom::geography, e.geom_point::geography) AS d
FROM energy_build.energy_assets e
JOIN energy_build.cat_source c ON c.category = e.category AND c.src IN ('solar', 'wind', 'battery')
JOIN energy_build.osm_plants o ON o.src = c.src AND o.geom && ST_Expand(e.geom_point, 0.05) AND ST_DWithin(o.geom::geography, e.geom_point::geography, 2000)
WHERE e.geom_footprint IS NULL AND e.geom_point IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM energy_build.energy_assets u WHERE u.osm_ref = o.osm_type || o.osm_id)
  AND (c.src <> 'solar' OR energy_solar_mw(o.area_m2, e.state::text, 'fixed', NULL, 'osm') / nullif(e.capacity_mw, 0) BETWEEN 0.33 AND 3);
CREATE TABLE energy_build.pick AS
SELECT DISTINCT ON (osm_type, osm_id) * FROM (SELECT DISTINCT ON (asset_id) * FROM energy_build.cand ORDER BY asset_id, d) a
ORDER BY osm_type, osm_id, d;
UPDATE energy_build.energy_assets e
SET geom_footprint = ST_Multi(p.geom), footprint_source = 'OSM within 2 km, size-checked', osm_ref = p.osm_type || p.osm_id,
    osm_capacity_mw = p.osm_capacity_mw
FROM energy_build.pick p WHERE p.asset_id = e.asset_id;
DROP TABLE energy_build.cand, energy_build.pick;
-- sizes: area, acres, length x width (feet) of the smallest rotated rectangle, in a local metric projection
ALTER TABLE energy_build.energy_assets ADD COLUMN area_m2 double precision, ADD COLUMN acres double precision,
  ADD COLUMN length_ft double precision, ADD COLUMN width_ft double precision;
UPDATE energy_build.energy_assets SET area_m2 = ST_Area(geom_footprint::geography) WHERE geom_footprint IS NOT NULL;
UPDATE energy_build.energy_assets e SET acres = round((area_m2 / 4046.856)::numeric, 2),
  length_ft = round((greatest(d.a, d.b) * 3.28084)::numeric), width_ft = round((least(d.a, d.b) * 3.28084)::numeric)
FROM (SELECT asset_id, ST_Distance(ST_PointN(r, 1), ST_PointN(r, 2)) AS a, ST_Distance(ST_PointN(r, 2), ST_PointN(r, 3)) AS b
      FROM (SELECT asset_id, ST_ExteriorRing(ST_OrientedEnvelope(ST_Transform(geom_footprint, _ST_BestSRID(geom_footprint::geography)))) AS r
            FROM energy_build.energy_assets WHERE geom_footprint IS NOT NULL) q
      WHERE GeometryType(r) = 'LINESTRING') d
WHERE d.asset_id = e.asset_id;
ALTER TABLE energy_build.energy_assets ADD PRIMARY KEY (asset_id);
CREATE INDEX energy_assets_footprint ON energy_build.energy_assets USING gist (geom_footprint);
CREATE INDEX energy_assets_cat ON energy_build.energy_assets (category, status, capacity_mw, first_year);
CREATE INDEX energy_assets_state ON energy_build.energy_assets (state);
CREATE INDEX energy_assets_eia ON energy_build.energy_assets (eia_plant_id);

-- ---------- OSM plants that match no asset ----------
CREATE TABLE energy_build.energy_osm_extra AS
SELECT 'osm:' || o.osm_type || o.osm_id AS extra_id, o.osm_type, o.osm_id, o.name, o.state, o.src AS plant_source,
       coalesce(c.category, CASE o.src WHEN 'solar' THEN 'solar_pv' WHEN 'wind' THEN 'wind_onshore' ELSE 'other' END) AS category,
       o.osm_capacity_mw, o.start_year, o.area_m2, o.tags->>'location' AS location, o.tags->>'operator' AS operator_tag,
       ST_Multi(o.geom)::geometry(MultiPolygon, 4326) AS geom
FROM energy_build.osm_plants o
LEFT JOIN LATERAL (SELECT category FROM energy_build.cat_source c WHERE c.src = o.src ORDER BY category LIMIT 1) c ON true
WHERE NOT EXISTS (SELECT 1 FROM energy_build.energy_assets e WHERE e.osm_ref = o.osm_type || o.osm_id)
  AND NOT EXISTS (SELECT 1 FROM energy_build.energy_assets e WHERE e.geom_footprint && o.geom AND ST_Intersects(e.geom_footprint, o.geom))
  AND NOT EXISTS (SELECT 1 FROM energy_build.energy_assets e JOIN energy_build.cat_source cs ON cs.category = e.category
                  WHERE cs.src IS NOT DISTINCT FROM o.src AND e.geom_point && ST_Expand(o.geom, 0.05) AND ST_DWithin(e.geom_point::geography, o.geom::geography, 300))
  -- another block of a bigger registry plant (multi-part farms: one block matched, the rest lie within 2 km)
  AND NOT EXISTS (SELECT 1 FROM energy_build.energy_assets e JOIN energy_build.cat_source cs ON cs.category = e.category
                  WHERE cs.src IS NOT DISTINCT FROM o.src AND e.geom_point && ST_Expand(o.geom, 0.05) AND ST_DWithin(e.geom_point::geography, o.geom::geography, 2000)
                    AND e.capacity_mw >= coalesce(o.osm_capacity_mw,
                          CASE WHEN o.src = 'solar' THEN energy_solar_mw(o.area_m2, o.state, 'fixed', o.start_year, 'osm') END, 0))
  AND NOT EXISTS (SELECT 1 FROM energy_build.osm_plants big   -- generator areas inside a plant outline are parts of it
                  WHERE big.osm_id <> o.osm_id AND big.tags->>'power' = 'plant' AND o.tags->>'power' = 'generator'
                    AND big.geom && o.geom AND ST_Contains(big.geom, ST_PointOnSurface(o.geom)));
ALTER TABLE energy_build.energy_osm_extra ADD COLUMN capacity_mw double precision, ADD COLUMN capacity_low_mw double precision,
  ADD COLUMN capacity_high_mw double precision, ADD COLUMN capacity_is_estimate boolean, ADD COLUMN capacity_source text;
UPDATE energy_build.energy_osm_extra SET capacity_mw = osm_capacity_mw, capacity_is_estimate = false, capacity_source = 'OSM plant:output:electricity'
WHERE osm_capacity_mw > 0;
-- rooftop arrays are not footprints of a farm: no area estimate for location=roof
UPDATE energy_build.energy_osm_extra
SET capacity_mw = energy_solar_mw(area_m2, state, 'fixed', start_year, 'osm'), capacity_is_estimate = true,
    capacity_low_mw = energy_solar_mw(area_m2, state, 'fixed', start_year, 'osm') * 0.675,
    capacity_high_mw = energy_solar_mw(area_m2, state, 'fixed', start_year, 'osm') * 1.461,
    capacity_source = 'estimate from OSM outline area (energy_solar_mw)'
WHERE capacity_mw IS NULL AND category = 'solar_pv' AND coalesce(location, '') NOT IN ('roof', 'rooftop') AND area_m2 >= 2000;
ALTER TABLE energy_build.energy_osm_extra ADD PRIMARY KEY (extra_id);
CREATE INDEX energy_osm_extra_geom ON energy_build.energy_osm_extra USING gist (geom);
CREATE INDEX energy_osm_extra_cat ON energy_build.energy_osm_extra (category, capacity_mw, start_year);

-- ---------- turbines, state totals ----------
CREATE TABLE energy_build.energy_turbines AS SELECT * FROM energy_build.turbines_src;
CREATE INDEX energy_turbines_geom ON energy_build.energy_turbines USING gist (geom);
CREATE TABLE energy_build.energy_state_totals AS SELECT * FROM energy_build.state_totals_src;
ALTER TABLE energy_build.energy_state_totals DROP COLUMN IF EXISTS geom;

-- ---------- one column set for the agent: registry rows, then OSM-only rows. geom = footprint, else the point ----------
CREATE TABLE energy_build.energy_query AS
SELECT asset_id AS id, 'registry'::text AS kind, category, name, state, status, capacity_mw, capacity_mw_dc, storage_mwh,
       capacity_mw AS capacity_low_mw, capacity_mw AS capacity_high_mw, capacity_is_estimate, capacity_source,
       first_year, latest_year, retired_year, eia_plant_id, osm_ref, area_m2, acres, length_ft, width_ft, footprint_source,
       coalesce(geom_footprint, ST_Multi(ST_Buffer(geom_point::geography, 100)::geometry))::geometry(MultiPolygon, 4326) AS geom,
       geom_point
FROM energy_build.energy_assets
UNION ALL
SELECT extra_id, 'osm', category, name, state, 'operating', capacity_mw, NULL, NULL, capacity_low_mw, capacity_high_mw,
       capacity_is_estimate, capacity_source, start_year, start_year, NULL, NULL, osm_type || osm_id, area_m2,
       round((area_m2 / 4046.856)::numeric, 2)::double precision, NULL, NULL, 'OSM', geom, ST_PointOnSurface(geom)
FROM energy_build.energy_osm_extra;
ALTER TABLE energy_build.energy_query ADD PRIMARY KEY (id);
CREATE INDEX energy_query_geom ON energy_build.energy_query USING gist (geom);
CREATE INDEX energy_query_point ON energy_build.energy_query USING gist (geom_point);
CREATE INDEX energy_query_cat ON energy_build.energy_query (category, status, capacity_mw, first_year);

-- ---------- swap into public ----------
BEGIN;
SET LOCAL lock_timeout = '5min';
DROP FUNCTION IF EXISTS energy_near(geometry, double precision);
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relname = 'energy_query' AND c.relkind = 'v') THEN
    DROP VIEW public.energy_query;
  END IF;
END $$;
DROP TABLE IF EXISTS public.energy_query, public.energy_assets, public.energy_osm_extra, public.energy_turbines,
  public.energy_state_totals;
ALTER TABLE energy_build.energy_assets SET SCHEMA public;
ALTER TABLE energy_build.energy_osm_extra SET SCHEMA public;
ALTER TABLE energy_build.energy_turbines SET SCHEMA public;
ALTER TABLE energy_build.energy_state_totals SET SCHEMA public;
ALTER TABLE energy_build.energy_query SET SCHEMA public;
CREATE OR REPLACE FUNCTION energy_near(g geometry, radius_m double precision DEFAULT 1000)
RETURNS SETOF public.energy_query LANGUAGE sql STABLE AS $$
  SELECT q.* FROM public.energy_query q
  WHERE (q.geom && g AND ST_Intersects(q.geom, g)) OR (q.geom_point && ST_Expand(g, radius_m / 50000.0) AND ST_DWithin(q.geom_point::geography, g::geography, radius_m))
  ORDER BY ST_Distance(q.geom_point::geography, g::geography)
$$;
GRANT SELECT ON public.energy_assets, public.energy_osm_extra, public.energy_turbines, public.energy_state_totals,
  public.energy_query TO osm_reader;
GRANT EXECUTE ON FUNCTION energy_solar_mw(double precision, text, text, integer, text), energy_wind_kw, energy_near TO osm_reader;
COMMENT ON TABLE public.energy_assets IS 'US energy assets (EIA-860M, USPVDB, USWTDB; OSM outlines), loaded by infra/aws/osm/energy.sh';
COMMIT;
DROP TABLE energy_build.cat_source, energy_build.osm_plants, energy_build.osm_eia, energy_build.assets_src,
  energy_build.footprints_src, energy_build.turbines_src, energy_build.state_totals_src;
ANALYZE public.energy_assets; ANALYZE public.energy_osm_extra; ANALYZE public.energy_turbines; ANALYZE public.energy_query;

-- ---------- report ----------
SELECT status, count(*), round(sum(capacity_mw)) AS mw FROM public.energy_assets GROUP BY 1;
SELECT coalesce(footprint_source, '(none)') AS footprint, count(*), round(sum(capacity_mw)) AS mw
FROM public.energy_assets WHERE status = 'operating' GROUP BY 1 ORDER BY 2 DESC;
SELECT category, count(*), count(capacity_mw) AS with_mw, count(*) FILTER (WHERE capacity_is_estimate) AS estimated,
       round(sum(capacity_mw)::numeric, 1) AS mw FROM public.energy_osm_extra GROUP BY 1 ORDER BY 2 DESC;
