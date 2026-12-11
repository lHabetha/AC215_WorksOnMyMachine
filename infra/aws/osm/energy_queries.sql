-- Query templates for the agent (psycopg parameters as %(name)s). All read public.energy_query (registry assets from
-- EIA-860M with USPVDB/USWTDB/OSM footprints, plus OSM-only plants with tagged or estimated MW) and public.regions.

-- Q1. Attribute query: "<category> with capacity > x (or < x), built after y [in <region>]"
--   categories: list from the vocabulary in README (e.g. {solar_pv}; "gas plant" -> {gas_combined_cycle,gas_turbine,...})
--   year semantics: first_year = year the first generator of that technology came online (EIA operating year);
--                   latest_year = most recent addition (use for "expanded after").
--   include_estimates: false -> registry and OSM-tagged MW only; true -> also OSM-only solar with estimated MW.
--   strict: for estimated rows compare the 80 % range instead of the point value (capacity_low_mw > x).
SELECT id, kind, category, name, state, status, capacity_mw, capacity_mw_dc, storage_mwh, capacity_is_estimate,
       capacity_low_mw, capacity_high_mw, capacity_source, first_year, latest_year, eia_plant_id, osm_ref,
       area_m2, acres, length_ft, width_ft, footprint_source,
       ST_X(geom_point) AS lon, ST_Y(geom_point) AS lat, ST_AsGeoJSON(geom, 6) AS geometry
FROM energy_query q
WHERE q.category = ANY(%(categories)s)
  AND q.status = %(status)s                                                     -- 'operating' (default) | 'planned'
  AND (%(min_mw)s::float IS NULL OR (CASE WHEN %(strict)s AND q.capacity_is_estimate THEN q.capacity_low_mw ELSE q.capacity_mw END) > %(min_mw)s)
  AND (%(max_mw)s::float IS NULL OR (CASE WHEN %(strict)s AND q.capacity_is_estimate THEN q.capacity_high_mw ELSE q.capacity_mw END) < %(max_mw)s)
  AND (%(year_after)s::int IS NULL OR q.first_year > %(year_after)s)
  AND (%(year_before)s::int IS NULL OR q.first_year < %(year_before)s)
  AND (%(include_estimates)s OR NOT q.capacity_is_estimate)
  AND (%(region)s::text IS NULL OR EXISTS (SELECT 1 FROM regions r WHERE r.id = %(region)s AND ST_Intersects(r.geom, q.geom_point)))
ORDER BY q.capacity_mw DESC NULLS LAST
LIMIT %(limit)s;

-- Q2. Enrich an Earthgrep search result (site bbox or footprint as GeoJSON) with the asset it shows.
SELECT id, category, name, capacity_mw, storage_mwh, capacity_is_estimate, capacity_low_mw, capacity_high_mw,
       first_year, capacity_source, round(ST_Distance(geom_point::geography, ST_GeomFromGeoJSON(%(site)s)::geography)) AS dist_m
FROM energy_near(ST_SetSRID(ST_GeomFromGeoJSON(%(site)s), 4326), 1000)
WHERE category = ANY(%(categories)s)
LIMIT 3;

-- Q3. A detection with no registry or OSM match: estimate from Earthgrep's own footprint (40 m cells x 1600 m2).
--     outline 'detected' uses a provisional offset; refit it on detections that overlap a USPVDB facility.
SELECT energy_solar_mw(%(area_m2)s::float, %(state)s::text, 'fixed', %(year)s::int, 'detected') AS mw,
       energy_solar_mw(%(area_m2)s::float, %(state)s::text, 'fixed', %(year)s::int, 'detected') * 0.675 AS low_mw,
       energy_solar_mw(%(area_m2)s::float, %(state)s::text, 'fixed', %(year)s::int, 'detected') * 1.461 AS high_mw;

-- Q4. State totals that have no per-site rows (rooftop solar, home batteries): answer as numbers, never as places.
SELECT state, rooftop_solar_mw_total, rooftop_solar_mw_residential, battery_pv_paired_mw, battery_pv_paired_installs
FROM energy_state_totals WHERE state = %(state)s;
