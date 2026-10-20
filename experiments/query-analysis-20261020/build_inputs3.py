import json, random
from shapely.geometry import shape
rows=[json.loads(l) for l in open('gt.jsonl') if l.strip().startswith('{')]
random.seed(3)
def centre(r):
    minx,miny,maxx,maxy=shape(r['geom']).bounds; return ((minx+maxx)/2,(miny+maxy)/2)
paved={'asphalt','concrete','paved'}
oos=[r for r in rows if r['kind']=='runway' and r['state'] in ('US-OK','US-NM','US-LA','US-AR','US-KS') and r['surface'] in paved and r['len_m']>=1500]
anyoos=[r for r in rows if r['kind']=='runway' and r['state'] in ('US-OK','US-NM','US-LA','US-AR','US-KS')]
random.shuffle(oos); random.shuffle(anyoos)
out={'air_rwycentre_oos_paved12':[{'id':r['id'],'points':[centre(r)]} for r in oos[:12]],
     'air_rwycentre_oos_paved24':[{'id':r['id'],'points':[centre(r)]} for r in oos[:24]],
     'air_rwycentre_oos_any12':[{'id':r['id'],'points':[centre(r)]} for r in anyoos[:12]]}
print(len(oos),len(anyoos),[ (r['surface'],r['len_m']) for r in anyoos[:12]])
json.dump(out,open('inputs3.json','w'))
