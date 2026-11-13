"""Whole history vs per-year keyframe at the same threshold, against the exact answer (plan §4.1, on the VM).

    uv run python scripts/matched_compare.py [--t 0.05]    # -> $EG_WORK/matched-compare-<run_id>.json and .md

Both layouts keep the same worst case (every stand-in has cos >= 1 - t to the true vector) and are searched by the
same rules (multiyear_ne.historystore, multiyear_ne.matched): exact on the cells each one holds, no cluster plan.
The ten queries of history_compare.py go through the try-it app's code (same examples, vector and lines) on four
storages:
- exact:    every cell of the full layers, both years scored (the answer the others approximate)
- full:     the full layers through the search service (/v1/change or /v1/search: cluster plan, candidate cap)
- history:  the whole-history store at t
- keyframe: the per-year keyframe at t, cut out of the store
Per query and storage: time of the second run, cells scored, registry counts (as in history_compare.py) and the
share of the top 50 sites within 120 m of an exact site.
"""

import argparse
import json
import time

from history_compare import QUERIES, K, counts, overlap

from earthgrep.runlog import get_logger, run
from multiyear_ne.historystore import store_dir
from multiyear_ne.layers import WORK
from multiyear_ne.matched import kf_dir
from multiyear_ne.tryit import QueryIn, run_query

log = get_logger("multiyear-ne")
STORAGES = ("exact", "full", "history", "keyframe")
FULL_BYTES = 69.6e9  # nine l40 years of New England (run 20261101T010938Z-4cbe0367)


def sizes(t: float) -> dict[str, float]:
    st = json.loads((store_dir(t) / "manifest.json").read_text())
    kf = json.loads((kf_dir(t) / "manifest.json").read_text())
    key = sum(f.stat().st_size for f in store_dir(t).glob("*.2025.npy"))  # the history cells' 2025 copy
    layer25 = st.get("key_bytes") or FULL_BYTES / 9
    hist = sum(r["bytes"] for r in st["regions"].values())
    kfb = sum(r["bytes"] for r in kf["regions"].values())
    return {"full": FULL_BYTES, "history": layer25 + hist + key, "keyframe": layer25 + kfb + key,
            "key_copy": key, "layer_2025": layer25}  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--t", type=float, default=0.05)
    args = p.parse_args()
    with run() as run_id:
        out: dict = {"run_id": run_id, "t": args.t, "k": K, "bytes": sizes(args.t), "queries": []}
        for name, q in QUERIES:
            row: dict = {"name": name, "query": q}
            for storage in STORAGES:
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
            for storage in STORAGES[1:]:
                row[storage]["overlap_exact"] = overlap(row[storage]["sites"], row["exact"]["sites"])
            out["queries"].append(row)
            log.info("matched", extra={"query": name, **{s: row[s]["search_s"] for s in STORAGES}})
            print(name, {s: (row[s]["search_s"], row[s].get("overlap_exact")) for s in STORAGES}, flush=True)
        path = WORK / f"matched-compare-{run_id}.json"
        path.write_text(json.dumps(out, indent=1, default=float))
        path.with_suffix(".md").write_text(table(out))
        print(path)


def table(out: dict) -> str:
    b = out["bytes"]
    gb = {s: f"{b[s] / 1e9:.1f} GB ({b[s] / b['full']:.0%})" for s in ("full", "history", "keyframe")}
    lines = [
        f"# Whole history vs per-year keyframe at t = {out['t']}, New England, run {out['run_id']}",
        "",
        f"Storage: full layers {gb['full']}, whole history {gb['history']}, keyframe {gb['keyframe']} (both with the "
        f"2025 layer, {b['layer_2025'] / 1e9:.1f} GB, and the history cells' 2025 copy, {b['key_copy'] / 1e9:.1f} GB).",
        "",
        "| query | search s: exact / full / history / keyframe | top-50 overlap with exact: full / history / keyframe "
        "| cells scored, M: history / keyframe | USPVDB / Hansen / NLCD: exact · history · keyframe |",
        "|---|---|---|---|---|",
    ]
    for r in out["queries"]:
        s = " / ".join(f"{r[x]['search_s']:.1f}" for x in STORAGES)
        o = " / ".join(f"{r[x]['overlap_exact']:.0%}" for x in STORAGES[1:])
        c = " / ".join(f"{r[x]['stats'].get('cells_scored', 0) / 1e6:.1f}" for x in ("history", "keyframe"))
        n = " · ".join("/".join(str(r[x]["counts"][k]) for k in ("uspvdb", "hansen", "nlcd_developed"))
                       for x in ("exact", "history", "keyframe"))  # fmt: skip
        lines.append(f"| {r['name']} | {s} | {o} | {c} | {n} |")
    lines += [
        "",
        f"Top {out['k']} sites per query. Search seconds of the second (warm) run, examples excluded. Overlap = share "
        "of a storage's sites with an exact site within 120 m. Counts as in history_compare.py. One-year queries score "
        "the 2025 build's cluster plan plus the cells stored for that year.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
