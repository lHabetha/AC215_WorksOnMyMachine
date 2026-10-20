import json,sys,collections
from evalexp import evaluate, SOL, AIR, T
from shapely.geometry import Point
from shapely.ops import transform
import os; inp=json.load(open(os.environ.get('INP','inputs2.json')))
out=json.load(open(sys.argv[1]))
groups=collections.defaultdict(list)
for r in out['results']: groups[r['name'].split('|')[0]].append(r)
def rr(runs, n=100):
    res=[];seen=[]
    for i in range(50):
        for r in runs:
            if i<len(r['sites']):
                s=r['sites'][i]; p=transform(T,Point(s[0],s[1]))
                if all(p.distance(q)>400 for q in seen): seen.append(p); res.append(s)
    return res[:n]
print('%-34s %5s %5s %5s %5s %5s %5s'%('group|method','p@25','p@50','p@100','dist','nonS','seedH'))
table={}
for g,runs in groups.items():
    seeds={it['id'] for it in inp[g]}
    gt=SOL if g.startswith('solar') else AIR
    def show(name, sites):
        e=evaluate(sites,gt,seeds); table[(g,name)]=e
        print('%-34s %5.2f %5.2f %5.2f %5d %5d %5d'%((g+'|'+name)[:34],e['p@25'],e['p@50'],e['p@100'],e['distinct@100'],e['distinct_nonseed@100'],e['seed_hits']))
    for r in runs:
        if ':' not in r['name']: show(r['name'].split('|')[1]+' (cos_bg %.2f)'%r['cos_q_bg'], r['sites'])
    show('multi-query RR', rr([r for r in runs if '|single:' in r['name']]))
    show('multi-query RR bg0.5', rr([r for r in runs if '|single_bg0.5:' in r['name']]))
    print()
json.dump({f'{g}|{n}':e for (g,n),e in table.items()},open(sys.argv[1].replace('.json','_eval.json'),'w'),indent=0)
