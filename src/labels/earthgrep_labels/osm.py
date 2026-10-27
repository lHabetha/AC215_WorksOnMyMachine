"""Ground-mounted solar sites from OpenStreetMap, per US state (a second, independent truth set next to USPVDB).

Bulk OSM goes through Geofabrik extracts, never Overpass (CLAUDE.md). pyosmium assembles areas from closed ways and
multipolygon relations. Kept:
- power=plant with plant:source=solar (or generator:source=solar): whole plants;
- power=generator with generator:source=solar mapped as an area: arrays, minus rooftops (location=roof/rooftop,
  generator:place=roof, or any building=* tag).
Areas within MERGE_GAP_M of each other (a plant and its arrays, blocks split by roads; many mappers draw every panel
row as its own area) are grouped into one site, and sites under MIN_AREA_HA are dropped (one l80 cell is 0.64 ha);
a site's year is the earliest start_date year among its parts (often missing: OSM rarely records it).
Data (c) OpenStreetMap contributors, ODbL.
"""

import re
from pathlib import Path

import geopandas as gpd
import osmium
import osmium.filter
import osmium.geom
import osmium.osm
import pandas as pd
import requests
from shapely import wkb

from earthgrep.runlog import get_logger

log = get_logger("labels")
MIN_AREA_HA = 0.5
MERGE_GAP_M = 100.0  # array blocks of one farm are often split by roads or tracks; group them
GEOFABRIK = "https://download.geofabrik.de/north-america/us/{slug}-latest.osm.pbf"
ATTRIBUTION = "(c) OpenStreetMap contributors (ODbL)"
STATE_SLUGS = {
    "AL": "alabama", "AZ": "arizona", "AR": "arkansas", "CA": "california", "CO": "colorado", "CT": "connecticut",
    "DE": "delaware", "DC": "district-of-columbia", "FL": "florida", "GA": "georgia", "ID": "idaho",
    "IL": "illinois", "IN": "indiana", "IA": "iowa", "KS": "kansas", "KY": "kentucky", "LA": "louisiana",
    "ME": "maine", "MD": "maryland", "MA": "massachusetts", "MI": "michigan", "MN": "minnesota",
    "MS": "mississippi", "MO": "missouri", "MT": "montana", "NE": "nebraska", "NV": "nevada",
    "NH": "new-hampshire", "NJ": "new-jersey", "NM": "new-mexico", "NY": "new-york", "NC": "north-carolina",
    "ND": "north-dakota", "OH": "ohio", "OK": "oklahoma", "OR": "oregon", "PA": "pennsylvania",
    "RI": "rhode-island", "SC": "south-carolina", "SD": "south-dakota", "TN": "tennessee", "TX": "texas",
    "UT": "utah", "VT": "vermont", "VA": "virginia", "WA": "washington", "WV": "west-virginia",
    "WI": "wisconsin", "WY": "wyoming",
}  # fmt: skip
ROOF = {"roof", "rooftop"}


def download(cache_dir: Path, state: str) -> Path:
    slug = STATE_SLUGS[state]
    path = Path(cache_dir) / "osm" / f"{slug}-latest.osm.pbf"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        with requests.get(GEOFABRIK.format(slug=slug), stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        tmp.replace(path)
    return path


def is_solar_area(tags: dict[str, str]) -> str | None:
    """'plant' / 'generator' if the tags describe ground-mounted solar, else None."""
    power = tags.get("power")
    if power == "plant" and "solar" in (tags.get("plant:source", ""), tags.get("generator:source", "")):
        return "plant"
    if power == "generator" and tags.get("generator:source") == "solar":
        if tags.get("location") in ROOF or tags.get("generator:place") in ROOF or "building" in tags:
            return None
        return "generator"
    return None


def start_year(value: str | None) -> float:
    m = re.search(r"(1[89]|20)\d\d", value or "")
    return float(m.group(0)) if m else float("nan")


def extract(pbf: Path) -> gpd.GeoDataFrame:
    """Every solar area in a .osm.pbf, unmerged, in WGS84."""
    wkbf = osmium.geom.WKBFactory()
    rows = []
    power = osmium.filter.KeyFilter("power")
    for obj in osmium.FileProcessor(str(pbf)).with_areas(power).with_filter(power):
        if not isinstance(obj, osmium.osm.Area):
            continue
        tags = dict(obj.tags)
        kind = is_solar_area(tags)
        if kind is None:
            continue
        try:
            geom = wkb.loads(wkbf.create_multipolygon(obj), hex=True)
        except RuntimeError:  # broken multipolygon in OSM
            continue
        rows.append({
            "osm_id": f"{'w' if obj.from_way() else 'r'}{obj.orig_id()}", "kind": kind, "name": tags.get("name"),
            "year": start_year(tags.get("start_date")), "geometry": geom,
        })  # fmt: skip
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)


def to_sites(areas: gpd.GeoDataFrame, state: str, gap_m: float = MERGE_GAP_M) -> gpd.GeoDataFrame:
    """Group areas lying within gap_m of each other into sites (a plant and its arrays, array blocks split by roads),
    keep the original outlines (not the dilated ones), drop sites under MIN_AREA_HA. Registry-like columns."""
    cols = ["facility_id", "name", "state", "year", "cap_ac_mw", "area_ha", "n_parts", "osm_ids", "geometry"]
    if areas.empty:
        return gpd.GeoDataFrame(columns=cols, geometry="geometry", crs=4326)
    eq = areas.to_crs(5070)
    grown = eq.buffer(gap_m / 2).union_all()
    clusters = gpd.GeoDataFrame(geometry=list(getattr(grown, "geoms", [grown])), crs=5070)
    eq = eq.assign(cluster=gpd.sjoin(eq, clusters, predicate="intersects", how="left")
                   .groupby(level=0)["index_right"].first())  # fmt: skip
    g = eq.groupby("cluster")
    attrs = pd.DataFrame({
        "name": g["name"].agg(lambda v: next((x for x in v if isinstance(x, str)), None)),
        "year": g["year"].min(),
        "n_parts": g.size(),
        "osm_ids": g["osm_id"].agg(lambda v: ",".join(sorted(v))[:500]),
    })  # fmt: skip
    sites = eq[["cluster", "geometry"]].dissolve(by="cluster").join(attrs)
    sites["area_ha"] = sites.geometry.area / 1e4
    sites = sites[sites.area_ha >= MIN_AREA_HA].to_crs(4326).reset_index(drop=True)
    sites["facility_id"] = [f"osm-{state}-{i}" for i in range(len(sites))]
    sites["state"] = state
    sites["cap_ac_mw"] = float("nan")
    return gpd.GeoDataFrame(sites[cols], geometry="geometry", crs=4326)


def build(cache_dir: Path, labels_dir: Path, state: str) -> Path:
    """Write data/labels/osm/solar/{state}.parquet and return its path."""
    areas = extract(download(cache_dir, state))
    sites = to_sites(areas, state)
    out = Path(labels_dir) / "osm" / "solar" / f"{state}.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    sites.to_parquet(out)
    log.info("osm solar", extra={"state": state, "areas": len(areas), "sites": len(sites),
                                 "with_year": int(sites.year.notna().sum())})  # fmt: skip
    return out


def load(labels_dir: Path, states: list[str]) -> gpd.GeoDataFrame:
    paths = [Path(labels_dir) / "osm" / "solar" / f"{s}.parquet" for s in states]
    missing = [p.stem for p in paths if not p.exists()]
    if missing:
        raise FileNotFoundError(f"no OSM solar labels for {missing}; run: python -m earthgrep_labels osm --states ...")
    return gpd.GeoDataFrame(pd.concat([gpd.read_parquet(p) for p in paths], ignore_index=True), crs=4326)
