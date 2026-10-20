import json,sys
r=json.load(open(sys.argv[1]))
ev=r['events']
checks={e['data']['site_id']:e['data'] for e in ev if e['type']=='check'}
res=[e for e in ev if e['type']=='results'][0]['data']
feats=res['sites']['features']
json.dump(feats,open(sys.argv[1].replace('.json','_raw.json'),'w'))
print('n raw', len(feats), 'bbox', res['bbox'])
for f in feats:
    p=f['properties']; c=f['geometry']['coordinates']
    ch=checks.get(f['id'],{})
    print(p['rank'], f['id'], '%.4f'%p['similarity'], p['cell_count'], int(p['area_m2']), '%.4f,%.4f'%(c[1],c[0]), ch.get('status','-'), (ch.get('reason') or '')[:70])
for e in ev:
    if e['type']=='message': print('MSG', e['data']['text'])
