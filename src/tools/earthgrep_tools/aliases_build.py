"""Build data/region_aliases.json (the alias table of earthgrep_tools.aliases) from Wikidata and the index regions.

    python -m earthgrep_tools build-aliases [--raw wikidata.json]

Per index region: Wikidata id, English labels and alt labels, labels in the country's own languages, and the land
area of its outline (geodesic, from data/regions.geojson.gz), which gives the cell estimates. Per country of the
world: ISO2/ISO3, Wikidata id and English names, so a country outside our 49 is recognised as outside coverage.
Regions are matched by ISO 3166-2 (P300) first, then by name inside the country; MATCH below fixes the rest.
Wikidata is CC0. Run once when the regions change; the output is committed.
"""

import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

from earthgrep.runlog import get_logger
from earthgrep_tools.aliases import fold
from earthgrep_tools.settings import USER_AGENT
from earthgrep_tools.states import COUNTRY_NAMES, DATA_FILE, _load

log = get_logger("tools.aliases_build")
OUT = Path(__file__).parent / "data" / "region_aliases.json"
SPARQL = "https://query.wikidata.org/sparql"
# Official languages whose labels count as names (Greek script folds to nothing in ASCII, so el is left out).
LANGS = {"BE": "nl fr de", "BZ": "en es", "CA": "en fr", "CH": "de fr it", "CZ": "cs", "DK": "da", "FI": "fi sv",
         "GB": "en cy", "HU": "hu", "IE": "en ga", "NL": "nl", "NO": "nb nn no", "PL": "pl", "SE": "sv",
         "EE": "et", "IS": "is", "LT": "lt", "LU": "lb fr de", "LV": "lv", "SI": "sl", "SK": "sk", "UA": "uk",
         "SR": "nl", "AT": "de", "DE": "de", "FR": "fr", "GF": "fr", "IT": "it", "BR": "pt", "PT": "pt",
         "ES": "es ca eu gl", "GY": "en", "US": "en"}  # fmt: skip
# Regions the automatic match misses or gets twice (checked by hand on 29 Oct 2026); None = no Wikidata item.
MATCH = {"BE-BrusselsHoofdstedelijk": "Q240", "BE-WallonneGewest": "Q231", "BE-VlaamsGewest": "Q9337",
         "CL-Regia3NDeAysanDelGralIba": "Q2181", "CL-Regia3NDeMagallanesYAnta": "Q2189",
         "CL-Regia3NDelLibertadorBern": "Q2133", "ES-CatalunaCatalunya": "Q5705", "ES-CiudadAutonomaDeCeuta": "Q5823",
         "ES-IllesBalears": "Q107356467", "ES-PaisVascoEuskadi": "Q3995", "GR-AI": "Q9380366", "GR-EM": "Q9254348",
         "GR-MA": "Q130321", "GR-MH": "Q5249082", "GR-PW": "Q11815506", "GR-TC": "Q11836920", "AR-Z": "Q44821",
         "CH-BE": "Q11911", "ES-Cantabria": "Q3946", "ES-ComunidadDeMadrid": "Q5756",
         "ES-ComunidadForalDeNavarra": "Q4018", "ES-RegionDeMurcia": "Q5772", "MX-Mexico": "Q82112",
         "PE-CAL": "Q2071352", "CL-Regia3NDelBaoBao": "Q2170", "EC-Cotopaxi": "Q241140",
         "ES-CiudadAutonomaDeMelilla": "Q5831", "ES-PrincipadoDeAsturias": "Q3934", "GR-AT": "Q9161823",
         "GR-CR": "Q11748141", "MX-DistritoFederal": "Q1489", "NO-30": "Q56407178", "NO-38": "Q56405721",
         "NO-54": "Q52600648"}  # fmt: skip
CELL_M2 = {40: 1600.0, 320: 102_400.0}


def fix_mojibake(s: str) -> str:
    """Names of the world build that were UTF-8 read as Latin-1 ("RegiÃ³n" -> "Región")."""
    try:
        return s.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return s


def _query(c: httpx.Client, sparql: str) -> list[dict[str, str]]:
    for i in range(4):
        r = c.post(SPARQL, data={"query": sparql})
        if r.status_code == 200:
            return [{k: v["value"] for k, v in b.items()} for b in r.json()["results"]["bindings"]]
        time.sleep(5 * (i + 1))
    r.raise_for_status()
    return []


def fetch() -> dict[str, list[dict[str, str]]]:
    hdr = {"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}
    with httpx.Client(headers=hdr, timeout=120) as c:
        countries = _query(
            c,
            """SELECT ?c ?iso ?iso3 ?name ?kind WHERE {
          ?c wdt:P297 ?iso . OPTIONAL { ?c wdt:P298 ?iso3 }
          { ?c rdfs:label ?name BIND("label" AS ?kind) } UNION { ?c skos:altLabel ?name BIND("alt" AS ?kind) }
          FILTER(lang(?name) = "en") }""",
        )
        subs = []
        for cc in COUNTRY_NAMES:
            langs = ", ".join(f'"{x}"' for x in LANGS.get(cc, "es").split())
            subs += _query(
                c,
                f"""SELECT ?r ?code ?name ?kind ?ended WHERE {{
              ?r wdt:P300 ?code . FILTER(STRSTARTS(?code, "{cc}-")) OPTIONAL {{ ?r wdt:P576 ?ended }}
              {{ ?r rdfs:label ?name BIND(CONCAT("label-", lang(?name)) AS ?kind)
                 FILTER(lang(?name) IN ("en", {langs})) }}
              UNION
              {{ ?r skos:altLabel ?name BIND("alt" AS ?kind) FILTER(lang(?name) = "en") }} }}""",
            )
            time.sleep(1)
        extra = " ".join(f"wd:{q}" for q in MATCH.values() if q)
        subs += _query(
            c,
            f"""SELECT ?r ?name ?kind WHERE {{ VALUES ?r {{ {extra} }}
          {{ ?r rdfs:label ?name BIND(CONCAT("label-", lang(?name)) AS ?kind)
             FILTER(lang(?name) IN ("en", "es", "nl", "fr", "ca", "eu")) }}
          UNION {{ ?r skos:altLabel ?name BIND("alt" AS ?kind) FILTER(lang(?name) = "en") }} }}""",
        )
    return {"countries": countries, "subdivisions": subs}


def _area_km2(geometry: dict[str, Any]) -> float:
    from pyproj import Geod
    from shapely.geometry import shape

    area, _ = Geod(ellps="WGS84").geometry_area_perimeter(shape(geometry))
    return abs(area) / 1e6


def build(raw: dict[str, list[dict[str, str]]], out: Path = OUT, only: set[str] | None = None) -> Path:
    """Write the table; `only` limits it to some region ids (tests)."""
    items: dict[str, dict[str, Any]] = defaultdict(lambda: {"codes": set(), "names": set(), "ended": False, "en": None})
    for row in raw["subdivisions"]:
        d = items[row["r"].rsplit("/", 1)[1]]
        d["codes"] |= {row["code"]} if "code" in row else set()
        d["names"].add(row["name"])
        d["ended"] |= "ended" in row
        d["en"] = row["name"] if row.get("kind") == "label-en" else d["en"]
    fc = _load()[1]
    regions: list[dict[str, Any]] = []
    for f in fc["features"]:
        p = f["properties"]
        if only is not None and p["id"] not in only:
            continue
        rid, name = p["id"], fix_mojibake(p["name"])
        qid = MATCH.get(rid, "")
        if qid == "" and "-" in rid:
            live = {q: d for q, d in items.items() if not d["ended"]}
            hits = [q for q, d in live.items() if rid in d["codes"]] or [
                q for q, d in live.items()
                if any(c.startswith(p["country"] + "-") for c in d["codes"]) and fold(name) in map(fold, d["names"])
            ]  # fmt: skip
            qid = hits[0] if len(hits) == 1 else None
        names = sorted({name} | (items[qid]["names"] if qid else set()), key=fold)
        area = _area_km2(f["geometry"])
        cells = {str(m): round(area * 1e6 / a) for m, a in CELL_M2.items()}
        label = COUNTRY_NAMES.get(rid) or (items[qid]["en"] if qid else None) or name
        regions.append(
            {"id": rid, "name": name, "label": label, "country": p["country"], "wikidata": qid, "names": names,
             "area_km2": round(area, 1), "cells": cells}
        )  # fmt: skip
    countries: dict[str, dict[str, Any]] = {}
    for row in raw["countries"]:
        if not (len(row["iso"]) == 2 and row["iso"].isalpha() and row["iso"].isupper()):
            continue  # Wikidata sometimes carries a subdivision code in P297 (Wales: "GB-WLS", seen 26 Nov 2026)
        c = countries.setdefault(row["iso"], {"iso3": row.get("iso3"), "wikidata": row["c"].rsplit("/", 1)[1],
                                              "label": None, "names": set()})  # fmt: skip
        c["names"].add(row["name"])
        c["label"] = row["name"] if row.get("kind") == "label" else c["label"]
    for iso, n in COUNTRY_NAMES.items():
        c = countries.setdefault(iso, {"iso3": None, "wikidata": None, "label": n, "names": set()})
        c["names"].add(n)
        c["label"] = n
    for r in regions:
        if r["id"] in countries:  # a whole country as one region: its names are the country's
            r["wikidata"] = countries[r["id"]]["wikidata"]
    data = {
        "source": f"Wikidata (CC0) + {DATA_FILE.name}",
        "cell_m2": CELL_M2,
        "countries": {k: v | {"names": sorted(v["names"], key=fold)} for k, v in sorted(countries.items())},
        "regions": regions,
    }
    lines = [json.dumps({k: v for k, v in data.items() if k not in ("countries", "regions")})[:-1] + ","]
    lines += ['"countries": {'] + [f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}," for k, v in
                                    data["countries"].items()]  # fmt: skip
    lines[-1] = lines[-1][:-1]
    lines += ['}, "regions": ['] + [json.dumps(r, ensure_ascii=False) + "," for r in regions]
    lines[-1] = lines[-1][:-1]
    out.write_text("\n".join([*lines, "]}"]) + "\n")
    json.loads(out.read_text())  # one object per line, still valid JSON
    missing = [r["id"] for r in regions if not r["wikidata"]]
    log.info("region aliases written", extra={"out": str(out), "regions": len(regions), "no_wikidata": missing})
    return out
