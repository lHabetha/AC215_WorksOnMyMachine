"""Compare the four label runs (Esri on x2, Sentinel-2 only x2) with each other and with the dev chat's labels."""

import json
import sys
from collections import Counter
from itertools import combinations

d = sys.argv[1]
runs = {n: json.load(open(f"{d}/out/{n}.json")) for n in ("Lesri1", "Lesri2", "Ls21", "Ls22")}
dev = json.load(open(f"{d}/dev_labels.json"))
YES = {"sure_yes", "likely_yes"}


def yes(label: str | None) -> bool | None:
    return None if label is None else label in YES


print("cost:", {n: r["cost_usd"] for n, r in runs.items()}, "total", round(sum(r["cost_usd"] for r in runs.values()), 3))
for phase in ("examples", "results"):
    n = len(runs["Ls21"]["phases"][phase]["items"])
    print(f"\n=== {phase} ({n})")
    lab = {k: [i["label"] for i in r["phases"][phase]["items"]] for k, r in runs.items()}
    lab["dev"] = [x[0] if x else None for x in dev[phase]]
    src = {k: [i["source"] for i in r["phases"][phase]["items"]] for k, r in runs.items()}
    for k, v in lab.items():
        c = Counter(v)
        print(f"  {k:7s} yes {sum(yes(x) or 0 for x in v):3d}  {dict(sorted(c.items(), key=str))}"
              + (f"  sources {dict(Counter(src[k]))}" if k in src else ""))
    print("  yes/no agreement (same label exactly in brackets):")
    for a, b in combinations(lab, 2):
        same_yes = sum(yes(x) == yes(y) for x, y in zip(lab[a], lab[b]))
        same = sum(x == y for x, y in zip(lab[a], lab[b]))
        print(f"    {a:7s} vs {b:7s}: {same_yes}/{n} ({same})")
    # places where Esri on got a sharp image in a run: does the yes/no differ from Sentinel-2 only?
    sharp = [i for i in range(n) if any(src[k][i] == "esri" for k in ("Lesri1", "Lesri2"))]
    flips = []
    for i in sharp:
        e = [yes(lab[k][i]) for k in ("Lesri1", "Lesri2") if src[k][i] == "esri"]
        s = [yes(lab[k][i]) for k in ("Ls21", "Ls22")]
        if set(e) != set(s) or len(set(s)) > 1:
            flips.append((i, [lab[k][i] for k in ("Lesri1", "Lesri2", "Ls21", "Ls22")], [src[k][i] for k in ("Lesri1", "Lesri2")]))
    print(f"  places with a sharp Esri image in an Esri run: {len(sharp)}; yes/no not stable across sources or runs: {len(flips)}")
    for i, labels, s in flips:
        print(f"    #{i + 1}: esri1/esri2/s2-1/s2-2 = {labels}  esri-run sources {s}")
        for k in ("Lesri1", "Ls21"):
            print(f"        {k}: {(runs[k]['phases'][phase]['items'][i]['reason'] or '')[:150]}")
