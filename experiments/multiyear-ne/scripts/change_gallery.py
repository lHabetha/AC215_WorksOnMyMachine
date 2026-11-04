"""NAIP before/after of the sites where exact and the per-year keyframe disagree, for change queries between two older
years (plan §4.1).

    uv run python scripts/change_gallery.py fetch [--t 0.05]    # on the VM -> $EG_WORK/change-gallery-<run_id>.json
    uv run python scripts/standin_gallery.py page <json> [verdicts.json] [out.html]

Between two older years the keyframe's top 50 overlaps the exact answer 80-94 % (matched_compare.py): its two years
hold different cells, so a cell missing from one year stands in with its 2025 vector, scored by that year's query.
Overlap with the exact answer is not the goal; this draws, for every site only one of the two lists has (and a sample
of the shared ones), the NAIP campaign at or before year A and the one at or after year B, so the lists can be judged
by whether the asked change is visible. Each keyframe site says, per year, whether its best cell has its own vector.
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from history_compare import QUERIES, K
from standin_gallery import BOTH_SAMPLE, near

CHANGE_QUERIES = [(n, q) for n, q in QUERIES if q["kind"] != "year" and q["year_to"] != 2025]
TEXTS = {
    "title": "Keyframe Change Check",
    "h1": "Do the keyframe's change sites show the change?",
    "lede": "Change queries between two older years on New England, top 50 sites each, from the exact answer (every "
    "cell's own vectors in both years) and from the per-year keyframe at t = {t}, where a cell with no stored vector "
    "for a year stands in with its 2025 vector. Each card shows the NAIP campaign at or before the first year and the "
    "one at or after the second; the yellow square is the site's best 40 m cell, each photo 240 m across. Sites in "
    "only one list are shown in full, shared sites as a sample.",
    "key_label": "Keyframe",
    "yes": "asked change",
    "verdicts": {"solar": "change shown", "not": "no such change", "unclear": "unclear"},
}


def campaigns(a: int, b: int, all_: tuple[int, ...]) -> tuple[int, int]:
    return max(c for c in all_ if c <= a), min(c for c in all_ if c >= b)


def fetch(t: float) -> None:
    from earthgrep.runlog import run
    from multiyear_ne import tryit
    from multiyear_ne.gallery import chip, year_index
    from multiyear_ne.layers import WORK

    kf = tryit.matched("keyframe")
    idxs = {y: year_index(tryit.NAIP_PARTS, y) for y in tryit.CAMPAIGNS}
    with run() as run_id:
        out: dict = {"run_id": run_id, "t": t, "k": K, "texts": TEXTS, "queries": []}
        for name, q in CHANGE_QUERIES:
            a, b = q["year_from"], q["year_to"]
            chips = campaigns(a, b, tryit.CAMPAIGNS)
            ex = tryit.run_query(tryit.QueryIn(**q, k=K, storage="exact"))["sites"]
            kk = tryit.run_query(tryit.QueryIn(**q, k=K, storage="keyframe"))["sites"]
            for s in kk:
                s["stored"] = {}
                for y in (a, b):
                    k = np.asarray(kf.kept[(s["region"], y)])
                    i = int(np.searchsorted(k, np.uint64(s["cell"])))
                    s["stored"][y] = bool(i < len(k) and k[i] == np.uint64(s["cell"]))
            groups = {
                "exact_only": [s for s in ex if not near(s, kk)],
                "key_only": [s for s in kk if not near(s, ex)],
                "both": [s for s in ex if near(s, kk)][:BOTH_SAMPLE],
            }
            with ThreadPoolExecutor(16) as pool:
                for g in groups.values():
                    got = pool.map(lambda s: [chip(idxs[c], s["lon"], s["lat"]) for c in chips], g)  # noqa: B023
                    for s, ch in zip(g, got, strict=True):
                        s["chips"] = [{"year": c, "src": src, "when": w} for c, (src, w) in zip(chips, ch, strict=True)]
            out["queries"].append({"name": name, "query": q, "n_exact": len(ex), "n_key": len(kk),
                                   "n_both": sum(near(s, kk) for s in ex), "groups": groups})  # fmt: skip
            print(name, {g: len(v) for g, v in groups.items()}, flush=True)
        path = WORK / f"change-gallery-{run_id}.json"
        path.write_text(json.dumps(out, default=float))
        print(path)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("step", choices=["fetch"])
    p.add_argument("--t", type=float, default=0.05)
    fetch(p.parse_args().t)


if __name__ == "__main__":
    main()
