"""One-year search on the stores: stand-ins scored by the year's query vs by the 2025 query (plan §4.1, on the VM).

    uv run python scripts/standin_query.py [--t 0.05]    # -> $EG_WORK/standin-query-<run_id>.json and .md

A cell the store keeps no year-Y vector for stands in with its 2025 vector. The query of a one-year search is built
from the examples' year-Y vectors, and it scores another year's vector of the same place lower (MA solar 2019: median
0.029, more than the 0.015 spread of the top 50), so stand-ins fall out of the list. key_query scores the stand-ins
with the concept built from the same kept examples' 2025 vectors instead. Per query: whole history and keyframe at t,
key_query off and on, against the exact answer (every cell of the full layer) as in matched_compare.py.
"""

import argparse
import json
import time

from history_compare import QUERIES, K, counts, overlap

from earthgrep.runlog import get_logger, run
from multiyear_ne.layers import WORK
from multiyear_ne.tryit import QueryIn, run_query

log = get_logger("multiyear-ne")
YEAR_QUERIES = [(n, q) for n, q in QUERIES if q["kind"] == "year"] + [
    ("Solar farms in Connecticut in 2018", {"concept": "solar", "kind": "year", "year_from": 2018, "year_to": 2018,
                                            "regions": ["US-CT"]}),
    ("Solar farms in New England in 2019", {"concept": "solar", "kind": "year", "year_from": 2019, "year_to": 2019}),
    ("Developed in Rhode Island in 2018", {"concept": "developed", "kind": "year", "year_from": 2018,
                                           "year_to": 2018, "regions": ["US-RI"]}),
    ("Farmland in Vermont in 2019", {"concept": "farmland", "kind": "year", "year_from": 2019, "year_to": 2019,
                                     "regions": ["US-VT"]}),
    ("Forest in New Hampshire in 2020", {"concept": "forest", "kind": "year", "year_from": 2020, "year_to": 2020,
                                         "regions": ["US-NH"]}),
    ("Golf courses in Massachusetts in 2018 (OSM)",
     {"concept": "osm", "osm_tag": "leisure=golf_course", "kind": "year", "year_from": 2018, "year_to": 2018,
      "regions": ["US-MA"]}),
]  # fmt: skip
RUNS = [("exact", "exact", False), ("history", "history", False), ("history+key", "history", True),
        ("keyframe", "keyframe", False), ("keyframe+key", "keyframe", True)]  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--t", type=float, default=0.05)
    args = p.parse_args()
    with run() as run_id:
        out: dict = {"run_id": run_id, "t": args.t, "k": K, "queries": []}
        for name, q in YEAR_QUERIES:
            row: dict = {"name": name, "query": q}
            for label, storage, key in RUNS:
                req = QueryIn(**q, k=K, storage=storage, key_query=key)
                run_query(req)
                t0 = time.perf_counter()
                res = run_query(req)
                row[label] = {
                    "seconds": round(time.perf_counter() - t0, 2),
                    "search_s": res["seconds"]["search"],
                    "counts": counts(q, res["sites"]),
                    "stats": res["stats"],
                    "sites": [{k: s.get(k) for k in ("lon", "lat", "region", "similarity", "uspvdb_year", "nlcd")}
                              for s in res["sites"]],
                }  # fmt: skip
            for label, _, _ in RUNS[1:]:
                row[label]["overlap_exact"] = overlap(row[label]["sites"], row["exact"]["sites"])
            out["queries"].append(row)
            print(name, {x: (row[x]["search_s"], row[x].get("overlap_exact")) for x, _, _ in RUNS}, flush=True)
        path = WORK / f"standin-query-{run_id}.json"
        path.write_text(json.dumps(out, indent=1, default=float))
        path.with_suffix(".md").write_text(table(out))
        print(path)


def table(out: dict) -> str:
    labels = [x for x, _, _ in RUNS[1:]]
    lines = [
        f"# One-year search, stand-ins by the year's query vs the 2025 query, t = {out['t']}, run {out['run_id']}",
        "",
        "| query | top-50 overlap with exact: " + " / ".join(labels) + " | search s: exact / " + " / ".join(labels)
        + " | USPVDB: exact / " + " / ".join(labels) + " |",
        "|---|---|---|---|",
    ]  # fmt: skip
    for r in out["queries"]:
        o = " / ".join(f"{r[x]['overlap_exact']:.0%}" for x in labels)
        s = " / ".join(f"{r[x]['search_s']:.1f}" for x in ["exact", *labels])
        n = " / ".join(str(r[x]["counts"]["uspvdb"]) for x in ["exact", *labels])
        lines.append(f"| {r['name']} | {o} | {s} | {n} |")
    lines += [
        "",
        f"Top {out['k']} sites. +key: cells without a year-Y vector (their 2025 vector stands in) are scored by the "
        "concept built from the same kept examples' 2025 vectors. Overlap = share of sites with an exact site within "
        "120 m. Search seconds of the second (warm) run.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
