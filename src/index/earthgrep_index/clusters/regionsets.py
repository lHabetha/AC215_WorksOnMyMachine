"""Region sets beyond the CONUS states: a GeoParquet (region, geometry, country, name, source) that a build shards by
(`--regions-file`).

    python -m earthgrep_index.clusters.regionsets americas-europe out.parquet [--only US-RI UY NL]

US: Census 1:5M states (50 + DC, as in the MS2 build). Elsewhere geoBoundaries gbOpen (open licences, attribution
per country in the `source` column), simplified geometries: ADM1 where a country is subgrouped, ADM0 otherwise.
Region ids: "US-MA", "<ISO2>-<admin-1 code>" (e.g. DE-BY, from shapeISO where it has one, else a slug of the
name) and "<ISO2>" for a whole country.
"""

import argparse
import re
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import geopandas as gpd

GB_API = "https://www.geoboundaries.org/api/current/gbOpen/{iso3}/{level}/"

# (ISO3, ISO2, subgrouped) for the set agreed with Linus on 26 Oct 2026 (doc "Earthgrep data build: regions and run").
AMERICAS_EUROPE: list[tuple[str, str, bool]] = [
    ("USA", "US", True),
    ("CAN", "CA", True),
    ("MEX", "MX", True),
    *((iso3, iso2, False) for iso3, iso2 in [("GTM", "GT"), ("BLZ", "BZ"), ("HND", "HN"), ("SLV", "SV")]),
    *((iso3, iso2, False) for iso3, iso2 in [("NIC", "NI"), ("CRI", "CR"), ("PAN", "PA")]),
    *((iso3, iso2, True) for iso3, iso2 in [("BRA", "BR"), ("ARG", "AR"), ("PER", "PE"), ("COL", "CO")]),
    *((iso3, iso2, True) for iso3, iso2 in [("BOL", "BO"), ("VEN", "VE"), ("CHL", "CL"), ("PRY", "PY")]),
    *((iso3, iso2, True) for iso3, iso2 in [("ECU", "EC"), ("URY", "UY")]),
    ("GUY", "GY", False),
    ("SUR", "SR", False),
    ("GUF", "GF", False),  # French Guiana: not in geoBoundaries' FRA ADM1 (metropolitan régions only)
    *((iso3, iso2, True) for iso3, iso2 in [("FRA", "FR"), ("ESP", "ES"), ("SWE", "SE"), ("DEU", "DE")]),
    *((iso3, iso2, True) for iso3, iso2 in [("FIN", "FI"), ("NOR", "NO"), ("POL", "PL"), ("ITA", "IT")]),
    *((iso3, iso2, True) for iso3, iso2 in [("GBR", "GB"), ("ROU", "RO"), ("GRC", "GR"), ("HUN", "HU")]),
    *((iso3, iso2, True) for iso3, iso2 in [("AUT", "AT"), ("CZE", "CZ"), ("CHE", "CH"), ("BEL", "BE")]),
    *((iso3, iso2, False) for iso3, iso2 in [("PRT", "PT"), ("IRL", "IE"), ("DNK", "DK"), ("NLD", "NL")]),
]
# Recluster of 26 Nov 2026 (Linus, project chat): Romania and Greece dropped; 8 European countries added. Small
# countries are one region (ADM0); Slovakia and Ukraine are split by admin-1 like their neighbours.
EUROPE_ADDED_2026_11: list[tuple[str, str, bool]] = [
    *((iso3, iso2, False) for iso3, iso2 in [("ISL", "IS"), ("LUX", "LU"), ("EST", "EE"), ("LVA", "LV")]),
    *((iso3, iso2, False) for iso3, iso2 in [("LTU", "LT"), ("SVN", "SI")]),
    *((iso3, iso2, True) for iso3, iso2 in [("SVK", "SK"), ("UKR", "UA")]),
]
EUROPE_DROPPED_2026_11 = {"RO", "GR"}
AMERICAS_EUROPE_V2: list[tuple[str, str, bool]] = [
    *(c for c in AMERICAS_EUROPE if c[1] not in EUROPE_DROPPED_2026_11),
    *EUROPE_ADDED_2026_11,
]
SETS = {
    "americas-europe": AMERICAS_EUROPE,
    "americas-europe-v2": AMERICAS_EUROPE_V2,
    "europe-added-2026-11": EUROPE_ADDED_2026_11,
}
# geoBoundaries' ADM1 is not the level people use here: Italy's ADM1 is 5 macro-regions, its ADM2 the 20 regioni.
LEVEL_OVERRIDE = {"ITA": "ADM2"}


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "", s.title())[:24] or "X"


def us_states(cache_dir: Path) -> gpd.GeoDataFrame:
    """50 states + DC from the Census file the MS2 build used (territories dropped)."""
    import geopandas as gpd

    from earthgrep_index.clusters.regionmap import CENSUS_STATES_5M_URL, conus_states

    conus_states(cache_dir)  # downloads the zip into the cache
    st = gpd.read_file(f"zip://{Path(cache_dir) / 'census' / Path(CENSUS_STATES_5M_URL).name}").to_crs(4326)
    st = st[~st.STUSPS.isin({"PR", "VI", "GU", "MP", "AS"})]
    return gpd.GeoDataFrame(
        {
            "region": "US-" + st.STUSPS.values,
            "country": "US",
            "name": st.NAME.values,
            "source": "US Census Bureau, cb_2024_us_state_5m",
        },
        geometry=st.geometry.values,
        crs=4326,
    )


def geoboundaries(iso3: str, iso2: str, subgrouped: bool, cache_dir: Path) -> gpd.GeoDataFrame:
    import geopandas as gpd
    import requests

    level = LEVEL_OVERRIDE.get(iso3, "ADM1") if subgrouped else "ADM0"
    path = Path(cache_dir) / "geoboundaries" / f"{iso3}-{level}.geojson"
    meta = requests.get(GB_API.format(iso3=iso3, level=level), timeout=120).json()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(meta["simplifiedGeometryGeoJSON"], timeout=600)
        r.raise_for_status()
        path.write_bytes(r.content)
    g = gpd.read_file(path).to_crs(4326)
    g["geometry"] = g.geometry.make_valid()  # Estonia's ADM0 (Nov 2026) has a free hole: union_all fails without this
    source = (
        f"geoBoundaries gbOpen {iso3} {level} ({meta.get('boundarySource', '')}; {meta.get('boundaryLicense', '')})"
    )
    if not subgrouped:
        return gpd.GeoDataFrame(
            {"region": [iso2], "country": iso2, "name": str(g.shapeName.iloc[0]), "source": source},
            geometry=[g.union_all()],
            crs=4326,
        )
    codes = []
    for iso in g.get("shapeISO", [None] * len(g)):
        ok = isinstance(iso, str) and iso.startswith(f"{iso2}-") and len(iso) > 3
        codes.append(iso.split("-", 1)[1].strip("*") if ok else None)
    # A code used by two units (MX-MEX for Mexico City and México state, EC-H twice) would merge them: use names.
    dup = {c for c in codes if c and codes.count(c) > 1}
    ids = [f"{iso2}-{c if c and c not in dup else slug(n)}" for c, n in zip(codes, g.shapeName, strict=True)]
    out = gpd.GeoDataFrame(
        {"region": ids, "country": iso2, "name": g.shapeName.values, "source": source},
        geometry=g.geometry.values,
        crs=4326,
    )
    # Several polygons with one id (multi-part units or reused codes): merge them.
    return gpd.GeoDataFrame(out.dissolve(by="region", aggfunc="first").reset_index())


def build(name: str, cache_dir: Path, only: list[str] | None = None) -> gpd.GeoDataFrame:
    import geopandas as gpd
    import pandas as pd

    parts = []
    for iso3, iso2, sub in SETS[name]:
        if only and not any(o == iso2 or o.startswith(f"{iso2}-") for o in only):
            continue
        parts.append(us_states(cache_dir) if iso3 == "USA" else geoboundaries(iso3, iso2, sub, cache_dir))
    g = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=4326)
    if only:
        g = g[[r in only or r.split("-", 1)[0] in only for r in g.region]]
    g["geometry"] = g.geometry.make_valid()
    if g.region.duplicated().any():
        raise SystemExit(f"duplicate region ids: {sorted(g.region[g.region.duplicated()])}")
    return gpd.GeoDataFrame(g.sort_values("region").reset_index(drop=True), crs=4326)


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="python -m earthgrep_index.clusters.regionsets", description=__doc__.split("\n")[0]
    )
    ap.add_argument("name", choices=sorted(SETS))
    ap.add_argument("out", type=Path)
    ap.add_argument("--cache-dir", type=Path, default=Path("data/cache"))
    ap.add_argument("--only", nargs="+", help="keep only these region ids or ISO2 countries (small test builds)")
    a = ap.parse_args()
    g = build(a.name, a.cache_dir, a.only)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    g.to_parquet(a.out)
    print(f"{len(g)} regions in {g.country.nunique()} countries -> {a.out}")
    print(g.groupby("country").size().to_string())


if __name__ == "__main__":
    main()
