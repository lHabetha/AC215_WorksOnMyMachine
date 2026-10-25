import json,sys,warnings
warnings.filterwarnings('ignore')
from shapely.geometry import shape, Point
from shapely.ops import transform
from shapely.strtree import STRtree
from pyproj import Transformer
T=Transformer.from_crs(4326,5070,always_xy=True).transform
rows=[json.loads(l) for l in open('gt.jsonl') if l.strip().startswith('{')]
inp=json.load(open('inputs.json'))
def gtset(kinds):
    g=[r for r in rows if r['kind'] in kinds and r.get('state','US-TX')=='US-TX']
    for r in g: r['g']=transform(T,shape(r['geom']))
    return g, STRtree([r['g'] for r in g])
SOL=gtset({'solar_plant','solar_gen'}); AIR=gtset({'aerodrome','runway'})
# runway -> aerodrome id mapping for distinct counts
aer=[r for r in AIR[0] if r['kind']=='aerodrome']; atree=STRtree([a['g'] for a in aer])
def obj_id(r):
    if r['kind']!='runway': return r['id']
    idx=atree.query(r['g'].buffer(500)); return aer[idx[0]]['id'] if len(idx) else r['id']
def evaluate(sites, gt, seeds, tol=300):
    g,tree=gt; hits=[]
    for lon,lat,sim,cells in sites:
        p=transform(T,Point(lon,lat)); best=None
        for i in tree.query(p.buffer(tol)):
            d=g[i]['g'].distance(p)
            if d<=tol and (best is None or d<best[0]): best=(d,obj_id(g[i]))
        hits.append(best[1] if best else None)
    def P(n): return sum(1 for h in hits[:n] if h)/max(1,min(n,len(hits)))
    distinct={h for h in hits if h}
    return {'p@25':round(P(25),2),'p@50':round(P(50),2),'p@100':round(P(100),2),'distinct@100':len(distinct),
            'distinct_nonseed@100':len(distinct-seeds),'seed_hits':sum(1 for h in hits if h in seeds), 'n':len(hits)}
if __name__=='__main__':
    out=json.load(open(sys.argv[1]))
    seedids={k.split(':',1)[1] for k in out['seedvecs']}
    print('%-42s %5s %5s %5s %5s %4s %4s %6s %6s %6s %s'%('run','p@25','p@50','p@100','dist','nonS','seed','top','50th','probeM','cos_bg / fracTX>=0.90'))
    single=[]
    for r in out['results']:
        gt=SOL if r['name'].startswith('solar') else AIR
        e=evaluate(r['sites'],gt,seedids)
        s=r['sites']
        if ':' in r['name']: single.append(r); 
        print('%-42s %5.2f %5.2f %5.2f %5d %4d %4d %6.3f %6.3f %6s %s %s'%(r['name'][:42],e['p@25'],e['p@50'],e['p@100'],e['distinct@100'],e['distinct_nonseed@100'],e['seed_hits'],s[0][2],s[49][2] if len(s)>49 else 0,r.get('probe_cos',{}).get('median','-'),r['cos_q_bg'],r['frac_tx_cells_above']['0.9']))
    if single:
        # union of per-seed searches, ranked by similarity, dedupe within 400 m
        allsites=sorted([s for r in single for s in r['sites']], key=lambda s:-s[2])
        kept=[]
        for s in allsites:
            p=transform(T,Point(s[0],s[1]))
            if all(p.distance(q)>400 for q,_ in kept): kept.append((p,s))
        e=evaluate([s for _,s in kept[:100]],SOL,seedids); print('UNION of single-seed searches', e)
        # round-robin interleave
        rr=[];seen=[]
        for i in range(50):
            for r in single:
                if i<len(r['sites']):
                    s=r['sites'][i]; p=transform(T,Point(s[0],s[1]))
                    if all(p.distance(q)>400 for q in seen): seen.append(p); rr.append(s)
        e=evaluate(rr[:100],SOL,seedids); print('ROUND-ROBIN of single-seed searches', e)
