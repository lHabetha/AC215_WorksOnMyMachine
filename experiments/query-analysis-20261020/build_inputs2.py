import json, random
import shapely
from shapely.geometry import shape
inp=json.load(open('inputs.json')); random.seed(11)
def cells(poly, n=25):
    g=shape(poly['geometry']); minx,miny,maxx,maxy=g.bounds; pts=[]
    tries=0
    while len(pts)<n and tries<20000:
        tries+=1; x,y=random.uniform(minx,maxx),random.uniform(miny,maxy)
        if g.contains(shapely.Point(x,y)): pts.append((x,y))
    return pts
out={'solar_agent':[{'id':p['id'],'points':cells(p)} for p in inp['solar_agent']],
     'solar_big20':[{'id':p['id'],'points':cells(p)} for p in inp['solar_big20']],
     'air_agent_poly':[{'id':p['id'],'points':cells(p)} for p in inp['air_agent']],
     'air_agent_rwy':inp['air_agent_rwy'],'air_oos_rwy':inp['air_oos_big_rwy'],'air_tx_rwy':inp['air_tx_big_rwy']}
json.dump(out,open('inputs2.json','w')); print({k:len(v) for k,v in out.items()})
