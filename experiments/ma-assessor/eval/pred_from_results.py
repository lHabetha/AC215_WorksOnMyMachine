"""The finished results (assemble.py) as predictions for score.py: what a user of the product would see.

    python pred_from_results.py <results.jsonl> <out.jsonl>     (every view of every property in the results)
"""

import json
import sys
from collections import defaultdict


def main(results: str, out: str) -> None:
    n = 0
    with open(out, "w") as f:
        for r in map(json.loads, open(results)):
            by = defaultdict(list)
            by[0] = []
            for x in r["findings"]:
                c = {"kind": x["kind"], "score": x["confidence"]}
                if x["shape"]:
                    c["poly"] = [[round(a * 1000, 1), round(b * 1000, 1)] for a, b in x["shape"]]
                by[x["view"]].append(c)
            for v, c in by.items():
                f.write(json.dumps({"parcel_id": r["parcel_id"], "view": v, "candidates": c}) + "\n")
            n += 1
    print(n, "properties")


if __name__ == "__main__":
    main(*sys.argv[1:3])
