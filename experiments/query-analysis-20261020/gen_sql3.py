import json
TAGS={'golf':["p.tags @> '{\"leisure\":\"golf_course\"}'"],
     'quarry':["p.tags @> '{\"landuse\":\"quarry\"}'"],
     'solar':["p.tags @> '{\"power\":\"plant\",\"plant:source\":\"solar\"}'","p.tags @> '{\"power\":\"generator\",\"generator:source\":\"solar\"}' AND p.area_m2 > 20000"]}
def concept(t): return 'golf' if 'golf' in t else 'quarry' if 'quarr' in t else 'solar'
runs={}
for l in open('runs.jsonl'):
    r=json.loads(l)
    if r['id'] in (29,30,31,32,33,34,37): runs[r['id']]=r
out=["\\set ON_ERROR_STOP 1","SELECT 'cancel', pg_cancel_backend(pid) FROM pg_stat_activity WHERE usename='osm_admin' AND state='active' AND pid<>pg_backend_pid();","SET statement_timeout='300s';"]
meta=json.load(open('meta2.json'))
for rid,r in sorted(runs.items()):
    c=concept(r['text']); reg=r['plan']['regions'][0]
    regsql = "SELECT ST_Union(geom) AS geom FROM regions WHERE searchable" if reg=='US' else f"SELECT geom FROM regions WHERE id='{reg}'"
    obj="SELECT p.osm_type||p.osm_id AS id, p.geom, p.area_m2 FROM osm_polygons p, rg WHERE ({}) AND ST_Intersects(p.geom, rg.geom)"
    objsql=" UNION ALL ".join(obj.format(t) for t in TAGS[c])
    kept=[s for s in r['seeds'] if s['kept']]
    ids=[]
    for s in kept:
        t,i=s['id'].split(':')[1].split('/'); ids.append(("W" if t=='way' else "R" if t=='relation' else "N")+i)
    poly=[s['id'].split(':')[1] for s in kept if s.get('polygon')]
    feats=[e for e in r['events'] if e['type']=='results'][0]['data']['sites']['features']
    pts=",".join(f"({f['properties']['rank']},{f['geometry']['coordinates'][0]},{f['geometry']['coordinates'][1]})" for f in feats)
    pre=f"CREATE TEMP TABLE o{rid} AS WITH rg AS ({regsql}) {objsql};\nCREATE INDEX ON o{rid} USING gist(geom);"
    out.append(pre)
    if poly:
        cond=" OR ".join(f"(p.osm_type='{'W' if t.startswith('way') else 'R'}' AND p.osm_id={t.split('/')[1]})" for t in poly)
        out.append(f"SELECT json_build_object('run',{rid},'kind','seed','id',p.osm_type||p.osm_id,'area_m2',round(p.area_m2),'geom',ST_AsGeoJSON(ST_SimplifyPreserveTopology(p.geom,0.00005),6)::json) FROM osm_polygons p WHERE {cond};")
    out.append(f"""WITH pts(rank,lon,lat) AS (VALUES {pts})
SELECT json_build_object('run',{rid},'kind','eval','rank',pts.rank,'hit',(SELECT o.id FROM o{rid} o WHERE o.geom && ST_Expand(ST_SetSRID(ST_MakePoint(pts.lon,pts.lat),4326),0.005) AND ST_DWithin(o.geom::geography, ST_SetSRID(ST_MakePoint(pts.lon,pts.lat),4326)::geography, 300) LIMIT 1)) FROM pts;""")
    out.append(f"SELECT json_build_object('run',{rid},'kind','size','n',count(*),'median_m2',percentile_cont(0.5) WITHIN GROUP (ORDER BY area_m2),'p25_m2',percentile_cont(0.25) WITHIN GROUP (ORDER BY area_m2),'share_ge_10ha',avg((area_m2>=1e5)::int)) FROM o{rid};")
    excl=",".join(f"'{i}'" for i in ids) or "''"
    out.append(f"""WITH s AS (SELECT id, geom FROM o{rid} WHERE area_m2 >= 20000 AND id NOT IN ({excl}) ORDER BY md5(id) LIMIT 30)
SELECT json_build_object('run',{rid},'kind','probe','id',s.id,'lon',ST_X(d.geom),'lat',ST_Y(d.geom)) FROM s, LATERAL ST_Dump(ST_GeneratePoints(s.geom, 8, 42)) d;""")
open('gt3.sql','w').write("\n".join(out)+"\n")
print('ok')
