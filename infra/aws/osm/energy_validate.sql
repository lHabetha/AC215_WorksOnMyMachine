-- Validation of a loaded energy database (run after energy.sh). Prints coverage and runs example user queries.
\pset footer off
\echo '== coverage: operating assets by footprint source'
SELECT coalesce(footprint_source, '(none)') AS footprint, count(*), round(sum(capacity_mw)) AS mw,
       round((100.0 * sum(capacity_mw) / sum(sum(capacity_mw)) OVER ())::numeric, 1) AS pct_mw
FROM energy_assets WHERE status = 'operating' GROUP BY 1 ORDER BY 3 DESC;
\echo '== coverage by category: share of MW with a footprint'
SELECT category, count(*), round(sum(capacity_mw)) AS mw,
       round((100.0 * sum(capacity_mw) FILTER (WHERE geom_footprint IS NOT NULL) / nullif(sum(capacity_mw), 0))::numeric, 1) AS pct_mw_with_footprint
FROM energy_assets WHERE status = 'operating' GROUP BY 1 ORDER BY 3 DESC;
\echo '== OSM-only plants'
SELECT category, count(*), count(capacity_mw) AS with_mw, count(*) FILTER (WHERE capacity_is_estimate) AS estimated,
       round(sum(capacity_mw)::numeric, 1) AS mw FROM energy_osm_extra GROUP BY 1 ORDER BY 2 DESC;

\echo '== Q: solar farms over 50 MW built after 2020 (US)'
SELECT count(*), round(sum(capacity_mw)) AS mw, count(*) FILTER (WHERE capacity_is_estimate) AS estimated
FROM energy_query WHERE category = 'solar_pv' AND status = 'operating' AND capacity_mw > 50 AND first_year > 2020;
SELECT name, state, capacity_mw, first_year, acres, footprint_source FROM energy_query
WHERE category = 'solar_pv' AND status = 'operating' AND capacity_mw > 50 AND first_year > 2020 ORDER BY capacity_mw DESC LIMIT 5;
\echo '== Q: solar farms under 5 MW built after 2022 in Massachusetts (incl. estimates)'
SELECT kind, count(*), count(*) FILTER (WHERE capacity_is_estimate) AS estimated FROM energy_query q
WHERE category = 'solar_pv' AND status = 'operating' AND capacity_mw < 5 AND first_year > 2022
  AND EXISTS (SELECT 1 FROM regions r WHERE r.id = 'US-MA' AND ST_Intersects(r.geom, q.geom_point)) GROUP BY 1;
\echo '== Q: battery storage over 100 MW built after 2022, Texas'
SELECT name, capacity_mw, storage_mwh, first_year FROM energy_query q
WHERE category = 'battery' AND status = 'operating' AND capacity_mw > 100 AND first_year > 2022 AND state = 'TX'
ORDER BY capacity_mw DESC LIMIT 5;
\echo '== Q: wind farms under 20 MW built before 2005'
SELECT count(*), round(sum(capacity_mw)) AS mw FROM energy_query
WHERE category IN ('wind_onshore', 'wind_offshore') AND status = 'operating' AND capacity_mw < 20 AND first_year < 2005;
\echo '== Q: gas plants over 1000 MW built after 2015'
SELECT name, state, capacity_mw, first_year, acres FROM energy_query
WHERE category = 'gas_combined_cycle' AND status = 'operating' AND capacity_mw > 1000 AND first_year > 2015 ORDER BY first_year DESC LIMIT 5;
\echo '== Q: planned solar over 500 MW'
SELECT count(*), round(sum(capacity_mw)) AS mw FROM energy_query WHERE category = 'solar_pv' AND status = 'planned' AND capacity_mw > 500;
\echo '== enrich: energy_near at a point inside a known plant (Gemini Solar, NV)'
SELECT id, name, capacity_mw, first_year, capacity_source FROM energy_near(
  (SELECT ST_PointOnSurface(geom_footprint) FROM energy_assets WHERE name ILIKE 'Gemini Solar%' AND category = 'solar_pv' LIMIT 1), 500) LIMIT 2;
\echo '== estimate: 40 ha detected solar footprint in Massachusetts'
SELECT round(energy_solar_mw(400000, 'MA', 'fixed', 2022, 'detected')::numeric, 1) AS mw;
\echo '== timing of Q1 (solar > 50 MW after 2020)'
EXPLAIN (ANALYZE, COSTS OFF, TIMING ON, SUMMARY ON)
SELECT id FROM energy_query WHERE category = 'solar_pv' AND status = 'operating' AND capacity_mw > 50 AND first_year > 2020;
