import json, random
import numpy as np
import shapely
from shapely.geometry import shape, mapping
rows=[json.loads(l) for l in open('gt.jsonl') if l.strip().startswith('{')]
byid={(r['kind'],r['id']):r for r in rows}
def poly(r): return {"id": r['id'], "geometry": r['geom']}
def runway_points(aero, n=25):
    ag=shape(aero['geom']).buffer(0.002)
    rws=[shape(r['geom']) for r in rows if r['kind']=='runway' and shape(r['geom']).intersects(ag)]
    pts=[]
    tot=sum(l.length for l in rws)
    for l in rws:
        k=max(2,int(round(n*l.length/tot))) if tot else 0
        for t in np.linspace(0.05,0.95,k):
            p=l.interpolate(t,normalized=True); pts.append((p.x,p.y))
    return pts[:n], len(rws)
out={}
# solar: agent seeds
agent_solar=['R20056372','R14118198','R14474036','R15688362','W579695442','R14474798','R14118121','R14118204']
out['solar_agent']=[poly(byid[('solar_plant',i)]) for i in agent_solar]
big=[r for r in rows if r['kind']=='solar_plant' and r['area_m2']>=1e6]
old=[r for r in big if (r.get('start') or '9999')[:4]<='2022']
print('big',len(big),'with start<=2022',len(old))
random.seed(7)
big_s=sorted(big,key=lambda r:r['id']); random.shuffle(big_s)
out['solar_big20']=[poly(r) for r in big_s[:20]]
out['solar_old']=[poly(r) for r in old[:20]]
# GT probe points: 30 non-seed plants >= 200k m2, 8 random inside points each
seedset=set(agent_solar)|{p['id'] for p in out['solar_big20']}|{p['id'] for p in out['solar_old']}
cand=[r for r in rows if r['kind']=='solar_plant' and r['area_m2']>=2e5 and r['id'] not in seedset]
random.shuffle(cand); probe=[]
for r in cand[:30]:
    g=shape(r['geom']); minx,miny,maxx,maxy=g.bounds
    pts=[]
    while len(pts)<8:
        x,y=random.uniform(minx,maxx),random.uniform(miny,maxy)
        if g.contains(shapely.Point(x,y)): pts.append((x,y))
    probe+= [{"id":f"{r['id']}#{j}","lon":x,"lat":y} for j,(x,y) in enumerate(pts)]
out['solar_probe']=probe
# airports
agent_air={'W112726921':'US-OK','W865839068':'US-OK','W797111706':'US-NM','W832746183':'US-NM','W1549589879':'US-NM','W808082684':'US-NM','W262282302':'US-LA'}
ad={r['id']:r for r in rows if r['kind']=='aerodrome'}
out['air_agent']=[poly(ad[i]) for i in agent_air]
out['air_agent_rwy']=[]
for i in agent_air:
    pts,n=runway_points(ad[i]); out['air_agent_rwy'].append({"id":i,"points":pts,"n_rwy":n})
def big_airports(states, minlen=2000):
    res=[]
    for a in ad.values():
        if a['state'] not in states or a.get('military')  : continue
        ag=shape(a['geom']).buffer(0.002)
        rws=[r for r in rows if r['kind']=='runway' and r['state']==a['state'] and r['surface'] in ('asphalt','concrete','paved') and r['len_m']>=minlen and shape(r['geom']).intersects(ag)]
        if rws: res.append(a)
    return res
oos=big_airports({'US-OK','US-NM','US-LA','US-AR','US-KS'})
txb=big_airports({'US-TX'})
print('big paved airports out-of-state',len(oos),'TX',len(txb))
random.shuffle(oos); random.shuffle(txb)
out['air_oos_big']=[poly(a) for a in oos[:12]]
out['air_oos_big_rwy']=[{"id":a['id'],"points":runway_points(a)[0]} for a in oos[:12]]
out['air_tx_big']=[poly(a) for a in txb[:12]]
out['air_tx_big_rwy']=[{"id":a['id'],"points":runway_points(a)[0]} for a in txb[:12]]
# airport probe points: runway points of 25 TX paved airports not used as seeds (5 pts each)
probe=[]
for a in txb[12:37]:
    pts=runway_points(a,5)[0]
    probe+=[{"id":f"{a['id']}#{j}","lon":x,"lat":y} for j,(x,y) in enumerate(pts)]
out['air_probe']=probe
json.dump(out,open('inputs.json','w'))
print({k:len(v) for k,v in out.items()}, 'bytes',len(json.dumps(out)))
print('names oos', [ad[p['id']]['name'] for p in out['air_oos_big']])
print('names tx', [ad[p['id']]['name'] for p in out['air_tx_big']])
