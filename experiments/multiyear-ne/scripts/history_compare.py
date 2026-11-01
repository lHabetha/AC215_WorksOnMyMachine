"""The same multiyear queries on full layers and on the whole-history store (Linus's part 1 + 2 comparison, on the VM).

    uv run python scripts/history_compare.py          # -> $EG_WORK/history-compare-<run_id>.json and .md

Each query goes through the try-it app's own code (multiyear_ne.tryit.run_query): the same examples, query vector
and lines, then once to the search service on full layers (/v1/change or /v1/search) and once to the store
(multiyear_ne.historystore). Per query and storage: the sites, the time, and three registry counts at each site's
best cell (USPVDB farm built in the window or operating in the year, Hansen loss in the window, NLCD became
developed). Between the two: overlap of the top 50 sites (a site matches when a site of the other list is within
120 m). Each query runs twice per storage; the second is timed.
"""

import json
import time

import numpy as np

from earthgrep.runlog import get_logger, run
from multiyear_ne.layers import WORK
from multiyear_ne.tryit import QueryIn, run_query

log = get_logger("multiyear-ne")
QUERIES = [
    ("Solar farms built 2018 → 2023", {"concept": "solar", "kind": "gained", "year_from": 2018, "year_to": 2023}),
    ("Farmland converted to solar 2018 → 2023",
     {"concept": "solar", "kind": "gained", "year_from": 2018, "year_to": 2023, "was": "farmland"}),
    ("Forest lost since 2020", {"concept": "forest", "kind": "lost", "year_from": 2020, "year_to": 2025}),
    ("Forest lost 2018 → 2021", {"concept": "forest", "kind": "lost", "year_from": 2018, "year_to": 2021}),
    ("Became developed since 2017", {"concept": "developed", "kind": "gained", "year_from": 2017, "year_to": 2025}),
    ("Became developed 2019 → 2023", {"concept": "developed", "kind": "gained", "year_from": 2019, "year_to": 2023}),
    ("Solar farms in Massachusetts in 2019 (OSM)",
     {"concept": "osm", "osm_tag": "plant:source=solar", "kind": "year", "year_from": 2019, "year_to": 2019,
      "regions": ["US-MA"]}),
    ("Forest in Connecticut in 2017", {"concept": "forest", "kind": "year", "year_from": 2017, "year_to": 2017,
                                       "regions": ["US-CT"]}),
    ("New golf courses 2017 → 2023 (OSM)",
     {"concept": "osm", "osm_tag": "leisure=golf_course", "kind": "gained", "year_from": 2017, "year_to": 2023}),
    ("Farmland lost 2017 → 2025", {"concept": "farmland", "kind": "lost", "year_from": 2017, "year_to": 2025}),
]  # fmt: skip
K = 50
DEVELOPED = ("developed, low", "developed, medium", "developed, high")


def counts(q: dict, sites: list[dict]) -> dict[str, int]:
    a, b = q["year_from"], q["year_to"]
    if q["kind"] == "year":
        solar = sum(1 for s in sites if s.get("uspvdb_year", 9999) < a)
    else:
        solar = sum(1 for s in sites if a < s.get("uspvdb_year", 0) < b)
    hansen = sum(1 for s in sites if q["kind"] != "year" and a < s.get("hansen_loss_year", 0) <= b)
    dev = sum(1 for s in sites if s.get("nlcd") and s["nlcd"][-1][1] in DEVELOPED and s["nlcd"][0][1] not in
              (*DEVELOPED, "developed, open space"))  # fmt: skip
    return {"uspvdb": solar, "hansen": hansen, "nlcd_developed": dev}


def overlap(x: list[dict], y: list[dict], m: float = 120.0) -> float:
    """Share of x's sites with a site of y within m metres."""
    if not x or not y:
        return float("nan")
    a = np.array([(s["lon"], s["lat"]) for s in x])
    b = np.array([(s["lon"], s["lat"]) for s in y])
    dy = (a[:, None, 1] - b[None, :, 1]) * 111_320.0
    dx = (a[:, None, 0] - b[None, :, 0]) * 111_320.0 * np.cos(np.radians(a[:, None, 1]))
    return float((np.hypot(dx, dy).min(axis=1) <= m).mean())


def main() -> None:
    with run() as run_id:
        out: dict = {"run_id": run_id, "k": K, "queries": []}
        for name, q in QUERIES:
            row: dict = {"name": name, "query": q}
            for storage in ("full", "history"):
                req = QueryIn(**q, k=K, storage=storage)
                run_query(req)
                t0 = time.perf_counter()
                res = run_query(req)
                row[storage] = {
                    "seconds": round(time.perf_counter() - t0, 2),
                    "search_s": res["seconds"]["search"],
                    "counts": counts(q, res["sites"]),
                    "stats": res["stats"],
                    "sites": [{k: s.get(k) for k in ("lon", "lat", "region", "change", "similarity", "uspvdb_year",
                                                     "hansen_loss_year", "nlcd")} for s in res["sites"]],
                }  # fmt: skip
            row["overlap_top50"] = overlap(row["history"]["sites"], row["full"]["sites"])
            out["queries"].append(row)
            log.info("compare", extra={"query": name, "overlap": row["overlap_top50"],
                                       "s": [row["full"]["seconds"], row["history"]["seconds"]]})  # fmt: skip
            print(name, row["overlap_top50"], row["full"]["counts"], row["history"]["counts"],
                  row["full"]["seconds"], row["history"]["seconds"], flush=True)  # fmt: skip
        path = WORK / f"history-compare-{run_id}.json"
        path.write_text(json.dumps(out, indent=1, default=float))
        path.with_suffix(".md").write_text(table(out))
        print(path)


def table(out: dict) -> str:
    lines = [
        f"# Full layers vs whole-history store, New England, run {out['run_id']}",
        "",
        "| query | top-50 overlap | USPVDB full / history | Hansen full / history | NLCD developed full / history "
        "| seconds full / history |",
        "|---|---|---|---|---|---|",
    ]
    for r in out["queries"]:
        f, h = r["full"], r["history"]
        lines.append(
            f"| {r['name']} | {r['overlap_top50']:.0%} | {f['counts']['uspvdb']} / {h['counts']['uspvdb']} | "
            f"{f['counts']['hansen']} / {h['counts']['hansen']} | {f['counts']['nlcd_developed']} / "
            f"{h['counts']['nlcd_developed']} | {f['seconds']:.1f} / {h['seconds']:.1f} |"
        )
    lines += [
        "",
        f"Top {out['k']} sites per query; counts are sites whose best cell is a USPVDB farm built in the window (one "
        "year: operating by then), has Hansen loss in the window, or became developed in NLCD. Overlap = share of the "
        "store's sites with a full-layer site within 120 m. Times are the second (warm) run, examples included.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
