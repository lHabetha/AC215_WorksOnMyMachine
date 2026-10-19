"""Atlas P1: OSM concepts (auto-enumerated tag=value pairs) and their objects, with splits.

    python -m c10.atlasconcepts

From DATA/labels/osm-features.parquet (c10.atlasosm): every key=value of KEYS (sport and similar ';'-lists split;
building only the large types exported) with >= MIN_TRAIN objects in TRAIN tiles and >= MIN_TEST in TEST tiles (tile =
the subset tile holding the object's representative point; MAIN split of c10.atlassplits). At most MAX_OSM concepts
(the most frequent; the rest are logged as dropped). TYPE: landcover for landuse / natural values whose median
polygon area is >= 10 ha (evaluated per cell), object otherwise (evaluated by distinct sites). POINT RULE: training
positives come from polygons only; a concept with < MIN_TRAIN training polygons is flagged point_dominated and may
use point cells for training (reported separately). Points are evaluated with a buffer of the radius of the
concept's median polygon (10-500 m), or DEFAULT_POINT_BUFFER_M without polygons. Site radius: st.site_radius of the
median polygon area (50 m for point-only concepts). Zero-shot folds: 5, by a hash of the concept id.
Outputs DATA/labels/concepts-osm.json and objects-osm.parquet (concept, object row, tile, split, side, ...).
"""

import hashlib
import json
from collections import defaultdict

import geopandas as gpd
import numpy as np

from c10.common import DATA, log, upload, write_json
from c10.st import layer, locate_many, site_radius

MIN_TRAIN, MIN_TEST = 30, 15
MAX_OSM = 320
LANDCOVER_KEYS = ("landuse", "natural")
LANDCOVER_MIN_M2 = 1e5
DEFAULT_POINT_BUFFER_M = 25.0
LIST_KEYS = ("sport", "crop", "plant:source", "generator:source")
SKIP_VALUES = {"yes", "no", "unknown", "other", "fixme"}


def fold_of(cid: str) -> int:
    return int(hashlib.sha256(cid.encode()).hexdigest(), 16) % 5


def tile_splits() -> tuple[dict, list]:
    s = json.loads((DATA / "labels" / "splits.json").read_text())
    return s, s["tiles"]


def main() -> None:
    from earthgrep_index.layerview import split_ids

    _, tiles = tile_splits()
    feats = gpd.read_parquet(DATA / "labels" / "osm-features.parquet")
    ids = locate_many(layer(40), feats["lat"].to_numpy(), feats["lon"].to_numpy())
    feats = feats[ids >= 0].reset_index(drop=True)
    tno = split_ids(ids[ids >= 0])[0]
    feats["tile"] = tno
    feats["split"] = [tiles[t]["split"] for t in tno]
    feats["side"] = [tiles[t]["side"] for t in tno]
    members: dict[str, list[int]] = defaultdict(list)
    for i, tj in enumerate(feats["tags"].to_numpy()):
        for k, v in json.loads(tj).items():
            for val in (v.split(";") if k in LIST_KEYS else [v]):
                val = val.strip()
                if val and val.lower() not in SKIP_VALUES:
                    members[f"{k}={val}"].append(i)
    split = feats["split"].to_numpy()
    pt = feats["from_point"].to_numpy()
    area = feats["area_m2"].to_numpy()
    cands, dropped = [], {}
    for name, rows in members.items():
        rows = np.array(rows)
        n = {s: int((split[rows] == s).sum()) for s in ("train", "val", "test")}
        if n["train"] < MIN_TRAIN or n["test"] < MIN_TEST:
            dropped[name] = f"too few objects {n}"
            continue
        cands.append((len(rows), name, rows, n))
    cands.sort(key=lambda c: -c[0])
    for _, name, _, n in cands[MAX_OSM:]:
        dropped[name] = f"beyond MAX_OSM={MAX_OSM} by count {n}"
    concepts, obj_rows = [], []
    for _, name, rows, n in cands[:MAX_OSM]:
        key = name.split("=", 1)[0]
        polys = rows[~pt[rows]]
        med = float(np.median(area[polys])) if len(polys) else None
        typ = "landcover" if key in LANDCOVER_KEYS and med is not None and med >= LANDCOVER_MIN_M2 else "object"
        ntrain_poly = int((split[polys] == "train").sum())
        buf = float(np.clip(np.sqrt(med / np.pi), 10, 500)) if med else DEFAULT_POINT_BUFFER_M
        cid = f"osm:{name}"
        concepts.append({
            "id": cid, "source": "osm", "name": name, "type": typ, "key": key, "n": n,
            "n_polygons": {s: int((split[polys] == s).sum()) for s in ("train", "val", "test")},
            "point_share": round(float(pt[rows].mean()), 3), "point_dominated": ntrain_poly < MIN_TRAIN,
            "median_area_m2": med, "area_pcts_m2": {str(q): round(float(np.percentile(area[polys], q)), 1)
                                                    for q in (5, 25, 50, 75, 95)} if len(polys) else None,
            "radius_m": site_radius(med) if med else 50.0, "point_buffer_m": round(buf, 1), "fold": fold_of(cid)})
        obj_rows.append(np.c_[np.full(len(rows), len(concepts) - 1), rows])
    pairs = np.concatenate(obj_rows)
    objs = feats.iloc[pairs[:, 1]].copy()
    objs.insert(0, "concept", [concepts[c]["id"] for c in pairs[:, 0]])
    objs.insert(1, "feature", pairs[:, 1])
    objs = objs.reset_index(drop=True)
    out = DATA / "labels"
    objs.to_parquet(out / "objects-osm.parquet")
    write_json(out / "concepts-osm.json", {"concepts": concepts, "dropped": dropped, "min_train": MIN_TRAIN,
                                           "min_test": MIN_TEST, "max_osm": MAX_OSM})
    for f in ("objects-osm.parquet", "concepts-osm.json"):
        upload(out / f, f"labels/{f}")
    log("done", concepts=len(concepts), dropped=len(dropped), objects=len(objs),
        landcover=sum(c["type"] == "landcover" for c in concepts), point_dominated=sum(c["point_dominated"] for c in concepts))


if __name__ == "__main__":
    main()
