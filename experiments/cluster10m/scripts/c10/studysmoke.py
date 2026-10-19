"""Smoke preparation: a 4-tile subset (the subset tiles holding the most study objects) in DATA/subset.json.

    C10_DATA=/mnt/data/study-smoke python -m c10.studysmoke --from /mnt/data/c10v2/subset.json --osm DIR
"""

import argparse
import json
from collections import Counter
from pathlib import Path

import geopandas as gpd

from c10.common import DATA, write_json


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="src", type=Path, required=True)
    p.add_argument("--osm", type=Path, required=True)
    p.add_argument("--n", type=int, default=4)
    args = p.parse_args()
    from earthgrep_index.layerview import LayerView, split_ids

    from c10.st import LAYERS, locate_many

    plan = json.loads(args.src.read_text())
    l40 = LayerView(LAYERS / "l40", plan["tiles"])
    objs = gpd.read_parquet(args.osm / "classes.parquet")
    rep = objs.geometry.representative_point()
    ids = locate_many(l40, rep.y.to_numpy(), rep.x.to_numpy())
    tiles = split_ids(ids[ids >= 0])[0]
    top = [l40.tiles[int(t)].tile_id for t, _ in Counter(tiles.tolist()).most_common(args.n)]
    keep = [i for i, t in enumerate(plan["tiles"]) if t in top]
    sub = {"tiles": [plan["tiles"][i] for i in keep], "zones": [plan["zones"][i] for i in keep]}
    sub["n_valid"] = LayerView(LAYERS / "l10", sub["tiles"]).n_valid
    write_json(DATA / "subset.json", sub)
    print(json.dumps({"tiles": sub["tiles"], "n_valid": sub["n_valid"]}))


if __name__ == "__main__":
    main()
