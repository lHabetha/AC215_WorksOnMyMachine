import json,collections
rows=[]
for f in ('gt2.jsonl','gt3.jsonl','gt37.jsonl'):
    for l in open(f):
        l=l.strip()
        if l.startswith('{'):
            d=json.loads(l)
            if f=='gt2.jsonl' and d['run'] not in (27,28): continue
            rows.append(d)
by=collections.defaultdict(lambda: collections.defaultdict(list))
for d in rows: by[d['run']][d['kind']].append(d)
runs={json.loads(l)['id']:json.loads(l) for l in open('runs.jsonl')}
summary={}
for rid in sorted(by):
    r=runs[rid]; k=by[rid]
    ev=sorted(k['eval'],key=lambda e:e['rank'])
    hits=[e['hit'] for e in ev]
    seeds_ids={('W' if s['id'].split(':')[1].startswith('way') else 'R')+s['id'].split('/')[-1] for s in r['seeds'] if s['kept']}
    def P(n): h=hits[:n]; return round(sum(1 for x in h if x)/len(h),2) if h else None
    feats=[e for e in r['events'] if e['type']=='results'][0]['data']['sites']['features']
    checks=[e['data']['status'] for e in r['events'] if e['type']=='check']
    sz=k['size'][0]
    summary[rid]={'text':r['text'],'p25':P(25),'p50':P(50),'distinct50':len({h for h in hits[:50] if h}),'seed_hits50':sum(1 for h in hits[:50] if h in seeds_ids),
        'confirmed':checks.count('confirmed'),'checked':len(checks),'n_osm':sz['n'],'median_ha':round(sz['median_m2']/1e4,1),'p25_ha':round(sz['p25_m2']/1e4,1),'share_ge_10ha':round(sz['share_ge_10ha'],2),
        'typical_m':r['plan'].get('typical_size_m'),'merge_m':round(r['search_stats'][0]['merge_m']),'seed_pair_live':r['query_vector_stats']['mean_pairwise_cos'],
        's1':feats[0]['properties']['similarity'],'s50':feats[min(49,len(feats)-1)]['properties']['similarity'],
        'n_seed_poly':len(k['seed']),'n_seed_kept':sum(1 for s in r['seeds'] if s['kept']),'n_probe':len(k['probe'])}
    print(rid, summary[rid])
json.dump(summary,open('summary2.json','w'),indent=1)
# exp4 inputs
inp={}
meta=json.load(open('meta2.json'))
for rid in sorted(by):
    k=by[rid]; m=meta[str(rid)]
    polyids={s['id'] for s in k['seed']}
    sp=[{'id':s['id'],'geometry':s['geom']} for s in k['seed']]
    pts=[]
    for s in m['seeds']:
        t=('W' if s['id'].split(':')[1].startswith('way') else 'R' if 'relation' in s['id'] else 'N')+s['id'].split('/')[-1]
        if t not in polyids: pts.append({'id':s['id'],'lon':s['lon'],'lat':s['lat']})
    pr=[{'id':f"{p['id']}#{i}",'lon':p['lon'],'lat':p['lat']} for i,p in enumerate(k['probe'])]
    inp[str(rid)]={'region':m['region'],'seed_polygons':sp,'seed_points':pts,'probes':pr,'s50':summary[rid]['s50']}
# TX runs 35/36 from earlier inputs
i1=json.load(open('inputs.json'))
inp['35']={'region':'US-TX','seed_polygons':i1['solar_agent'],'seed_points':[],'probes':[{'id':p['id'],'lon':p['lon'],'lat':p['lat']} for p in i1['solar_probe']],'s50':0.9017}
inp['36']={'region':'US-TX','seed_polygons':i1['air_agent'],'seed_points':[],'probes':[{'id':p['id'],'lon':p['lon'],'lat':p['lat']} for p in i1['air_probe']],'s50':0.9295}
json.dump(inp,open('inputs4.json','w'))
print({k:(len(v['seed_polygons']),len(v['seed_points']),len(v['probes'])) for k,v in inp.items()})
