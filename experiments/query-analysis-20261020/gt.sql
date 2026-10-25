\set ON_ERROR_STOP 1
SET statement_timeout = '300s';
WITH tx AS (SELECT geom FROM regions WHERE id='US-TX')
SELECT json_build_object('kind','solar_plant','id',p.osm_type||p.osm_id,'name',p.name,'area_m2',round(p.area_m2),
  'start',p.tags->>'start_date','mw',p.tags->>'plant:output:electricity',
  'lon',ST_X(ST_PointOnSurface(p.geom)),'lat',ST_Y(ST_PointOnSurface(p.geom)),
  'geom',ST_AsGeoJSON(ST_SimplifyPreserveTopology(p.geom,0.0001),6)::json)
FROM osm_polygons p, tx
WHERE p.tags @> '{"power":"plant","plant:source":"solar"}' AND ST_Intersects(p.geom, tx.geom);
WITH tx AS (SELECT geom FROM regions WHERE id='US-TX')
SELECT json_build_object('kind','solar_gen','id',p.osm_type||p.osm_id,'name',p.name,'area_m2',round(p.area_m2),
  'lon',ST_X(ST_PointOnSurface(p.geom)),'lat',ST_Y(ST_PointOnSurface(p.geom)),
  'geom',ST_AsGeoJSON(ST_SimplifyPreserveTopology(p.geom,0.0001),6)::json)
FROM osm_polygons p, tx
WHERE p.tags @> '{"power":"generator","generator:source":"solar"}' AND p.area_m2 > 20000 AND ST_Intersects(p.geom, tx.geom);
WITH st AS (SELECT id, geom FROM regions WHERE id IN ('US-TX','US-OK','US-NM','US-LA','US-AR','US-KS','US-CO'))
SELECT json_build_object('kind','aerodrome','state',st.id,'id',p.osm_type||p.osm_id,'name',p.name,'area_m2',round(p.area_m2),
  'icao',p.tags->>'icao','iata',p.tags->>'iata','atype',p.tags->>'aerodrome:type','military',p.tags->>'military',
  'lon',ST_X(ST_PointOnSurface(p.geom)),'lat',ST_Y(ST_PointOnSurface(p.geom)),
  'geom',ST_AsGeoJSON(ST_SimplifyPreserveTopology(p.geom,0.0002),6)::json)
FROM osm_polygons p JOIN st ON ST_Intersects(p.geom, st.geom)
WHERE p.tags @> '{"aeroway":"aerodrome"}';
WITH st AS (SELECT id, geom FROM regions WHERE id IN ('US-TX','US-OK','US-NM','US-LA','US-AR','US-KS','US-CO'))
SELECT json_build_object('kind','runway','state',st.id,'id',l.osm_type||l.osm_id,'ref',l.tags->>'ref','surface',l.tags->>'surface',
  'width',l.tags->>'width','len_m',round(ST_Length(l.geom::geography)),
  'geom',ST_AsGeoJSON(l.geom,6)::json)
FROM osm_lines l JOIN st ON ST_Intersects(l.geom, st.geom)
WHERE l.tags @> '{"aeroway":"runway"}';
