"""Regions of the recluster (26 Nov 2026): the world build's own regions.parquet minus Romania and Greece, plus the 8
added European countries from geoBoundaries (earthgrep_index.clusters.regionsets, set europe-added-2026-11). Keeping
the old file keeps every old region id and outline exactly as served today.

    python infra/aws/recluster/regions.py OLD.parquet OUT.parquet --cache-dir DIR [--live-manifest manifest.json]

--live-manifest: the live 40 m build's manifest.json; OLD must have exactly its region ids (catches a test file).
"""

import argparse
import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
from earthgrep_index.clusters.regionsets import EUROPE_DROPPED_2026_11, build


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("old", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--cache-dir", type=Path, default=Path("data/cache"))
    ap.add_argument("--live-manifest", type=Path)
    a = ap.parse_args()
    old = gpd.read_parquet(a.old)
    if a.live_manifest:
        live = set(json.loads(a.live_manifest.read_text())["regions"])
        if set(old.region) != live:
            raise SystemExit(
                f"{a.old}: {len(old)} regions, live build {len(live)}; only in the file: "
                f"{sorted(set(old.region) - live)[:10]}, only live: {sorted(live - set(old.region))[:10]}"
            )
        print(f"old file = the live build's {len(live)} region ids")
    kept = old[~old.country.isin(EUROPE_DROPPED_2026_11)]
    new = build("europe-added-2026-11", a.cache_dir).to_crs(old.crs)
    clash = set(kept.region) & set(new.region)
    if clash:
        raise SystemExit(f"region ids in both: {sorted(clash)}")
    g = gpd.GeoDataFrame(pd.concat([kept, new[kept.columns]], ignore_index=True), crs=old.crs)
    g = gpd.GeoDataFrame(g.sort_values("region").reset_index(drop=True), crs=old.crs)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    g.to_parquet(a.out)
    dropped = sorted(EUROPE_DROPPED_2026_11)
    print(f"old {len(old)} regions, dropped {len(old) - len(kept)} ({dropped}), added {len(new)}")
    print(f"{len(g)} regions in {g.country.nunique()} countries -> {a.out}")
    print(g.groupby("country").size().to_string())


if __name__ == "__main__":
    main()
