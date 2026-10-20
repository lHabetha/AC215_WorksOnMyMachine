import json,sys
from shapely.geometry import shape, Point
from shapely.ops import transform
from shapely.strtree import STRtree
from pyproj import Transformer
T=Transformer.from_crs(4326,5070,always_xy=True).transform
rows=[json.loads(l) for l in open('gt.jsonl') if l.strip().startswith('{')]
def load(kinds, state='US-TX'):
    out=[r for r in rows if r['kind'] in kinds and r.get('state','US-TX')==state]
    for r in out: r['g']=transform(T, shape(r['geom']))
    return out
def match(feats, gt, seeds_ids, tol=300):
    tree=STRtree([g['g'] for g in gt])
    res=[]
    for f in feats:
        c=f['geometry']['coordinates']; p=transform(T,Point(c))
        idx=tree.query(p.buffer(tol))
        best=None
        for i in idx:
            d=gt[i]['g'].distance(p)
            if d<=tol and (best is None or d<best[0]): best=(d,gt[i])
        res.append((f,best))
    return res
if __name__=='__main__':
    run=json.load(open(sys.argv[1])); kinds=sys.argv[2].split(',')
    feats=json.load(open(sys.argv[1].replace('.json','_raw.json')))
    gt=load(kinds)
    seeds={s['id'].split(':')[1].replace('relation/','R').replace('way/','W') for s in run['seeds'] if s['kept']}
    checks={e['data']['site_id']:e['data']['status'] for e in run['events'] if e['type']=='check'}
    hits=0; plants=set(); seedhits=0
    for f,b in match(feats,gt,seeds):
        p=f['properties']
        tag='-'
        if b:
            hits+=1; plants.add(b[1]['id'])
            tag='%s %s d=%dm%s'%(b[1]['id'],b[1]['name'],b[0],' SEED' if b[1]['id'] in seeds else '')
            if b[1]['id'] in seeds: seedhits+=1
        print(p['rank'],checks.get(f['id'],'-'),'%.4f'%p['similarity'],tag)
    print('results near OSM',hits,'/',len(feats),'distinct objects',len(plants),'on seeds',seedhits,'GT total',len(gt))
