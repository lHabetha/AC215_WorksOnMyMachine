"""REPORT.md of the cluster10m run after the v2 rerun (numbers only from result files; rebuilt after every step).

    python -m c10.report2
"""

import json
import os
import time
from pathlib import Path

import numpy as np

from c10.common import BUCKET, DATA
from c10.report import SPOT_USD_H, status_table

V1 = os.environ.get("C10_V1_BUCKET", "")
LABELS = ("k65536", "k131072", "k65536-sub25000000")
SHARES = ("0.0005", "0.001", "0.004")  # extrapolation shares (0.05 / 0.1 / 0.4 %)
US_CELLS = 86e9  # the plan's figure for all CONUS 10 m cells
OBJECT_GBPS = (2.0, 4.0)
FIRST_BYTE_S = 0.1  # object-storage first-byte latency per wave of parallel range requests [assumption]

DECISIONS = """\
- **Why v2.** v1 trained with FAISS, which sums its objective in float32: with 100M points of cosine ~0.96 the sum
  stalled at 2^24 = 16,777,216, FAISS reported "objective did not change" and stopped after 3 iterations (k = 65,536,
  and the 25M run) or 5 (k = 131,072). v1 results stay untouched under the prefix root; v2 writes to `v2/`.
- **Training (c10.train2).** Explicit iterations warm-started from the v1 centroids: HNSW assignment (efSearch 32, as
  in v1; brute force is memory-bound at ~40k points/s, step 0), centroid = normalised float64 sum of its points,
  empty clusters re-seeded by splitting the largest (FAISS's rule), quality = mean cosine of the same 1M check points
  as v1 to their nearest centroid (HNSW ef 128), in float64. Stop: relative change < 1e-4 in 2 consecutive
  iterations, at most 50.
- **Same subset, same exact reference.** The VM stopped after v1 (its self-shutdown could not be held back), which
  wiped the local SSD: v2 re-reads exactly the v1 subset tiles (checked: same tile list and valid-cell count) and
  reuses the v1 exact top-20,000 lists (exact search does not depend on the centroids).
- **Latency percentiles.** v1 stored median and p90 only; v2 stores every query's time, so p50/p95 for v2 and
  p50/p90 for v1 are compared (no v1 p95 exists).
- **OSM 10 m vs 40 m.** Queries: the seeds-v2 airport and solar-farm queries (the concepts with an OSM reference),
  seeds valid at both levels. Showdown rules (objects within 500 m, hit = cell within 100 m of the polygon). Same
  ground area: top 10,000 cells at 40 m vs top 160,000 at 10 m (also top 10,000 at 10 m). 10 m objects are linked
  on their 40 m parent cells (pairwise linkage of 160,000 dense 10 m cells is ~10^9 pairs); details in
  c10/osmcompare.py.
- **Order.** k = 65,536 chain, then OSM, then k = 131,072, then the 25M variant (owner's priority).
"""


def _load(p: Path) -> dict | None:
    return json.loads(p.read_text()) if p.exists() else None


def compare(label: str) -> str | None:
    e1, e2 = _load(DATA / "v1" / f"eval-{label}" / "eval.json"), _load(DATA / "work" / f"eval-{label}" / "eval.json")
    if not e2:
        return None
    rows = ["| share | recall@50 v1 → v2 | recall@1000 v1 → v2 | clusters v1 → v2 | latency v1 p50/p90 | v2 p50/p95 ms |",
            "|---|---|---|---|---|---|"]
    for s, v in e2["summary"].items():
        o = e1["summary"][s] if e1 else None
        l1 = (e1 or {}).get("latency", {}).get(s, {})
        l2 = e2.get("latency", {}).get(s, {})
        rows.append(
            f"| {float(s) * 100:g} % | {o['recall@50']['mean'] if o else ''} → {v['recall@50']['mean']} | "
            f"{o['recall@1000']['mean'] if o else ''} → {v['recall@1000']['mean']} | "
            f"{o['clusters_median'] if o else ''} → {v['clusters_median']} | {l1.get('median_ms', '')}/{l1.get('p90_ms', '')} | "
            f"{l2.get('median_ms', '')}/{l2.get('p95_ms', '')} |"
        )
    keys = ("gini", "share_in_largest_1pct", "max", "median", "empty")
    sizes = "| cluster sizes | " + " | ".join(keys) + " |\n|---|" + "---|" * len(keys) + "\n"
    for tag, e in (("v1", e1), ("v2", e2)):
        if e:
            sizes += f"| {tag} | " + " | ".join(str(e["sizes"].get(k)) for k in keys) + " |\n"
    worst = {s: v["recall@1000"]["min"] for s, v in e2["summary"].items()}
    return (f"### {label}: v1 (early centroids) vs v2 (converged)\n\nRecall = mean over {e2['queries']} queries "
            f"(tie-aware, exact int8 re-rank of every scanned cell); latency = one query at a time, page cache "
            f"dropped once per share.\n\n" + "\n".join(rows) + "\n\n" + sizes +
            f"\nWorst query recall@1000 (v2) per share: {worst}")


def training(label: str) -> str | None:
    t = _load(DATA / f"train-{label}" / "train.json")
    if not t:
        return None
    rows = ["| iter | check mean cos | rel. change | empty re-seeded | largest share | Gini | s |", "|---|---|---|---|---|---|---|"]
    for r in t["iterations"]:
        rows.append(f"| {r['iter']} | {r['check_mean_cos']:.6f} | {r.get('rel_change', ''):.2e} | {r.get('empty_reseeded', '')} | "
                    f"{r.get('largest_share', 0):.2e} | {r.get('gini', '')} | {r.get('s', '')} |"
                    if r["iter"] else f"| 0 (v1) | {r['check_mean_cos']:.6f} | | | | | |")
    head = {k: v for k, v in t.items() if k != "iterations"}
    return (f"### Training {label}\n\nCentroids: `{BUCKET}/train-{label}/centroids-k{t['k']}.npy`\n\n```json\n"
            + json.dumps(head, indent=1) + "\n```\n\n" + "\n".join(rows))


def osm() -> str | None:
    o = _load(DATA / "osm" / "osm-compare.json")
    if not o:
        return None
    rows = ["| variant | precision@50 mean / median | precision@200 mean / median |", "|---|---|---|"]
    for name, v in o["summary"].items():
        rows.append(f"| {name} | {v['precision@50']['mean']} / {v['precision@50']['median']} | "
                    f"{v['precision@200']['mean']} / {v['precision@200']['median']} |")
    pq = ["| query | concept | p@50 40m | p@50 10m area | p@50 10m count | p@200 40m | p@200 10m area | found: 10m only / 40m only / both |",
          "|---|---|---|---|---|---|---|---|"]
    for q, r in o["per_query"].items():
        d = o["found_differences_top200_objects"][q]
        pq.append(f"| {q} | {r['concept']} | {r['40m']['precision@50']} | {r['10m_same_area']['precision@50']} | "
                  f"{r['10m_same_count']['precision@50']} | {r['40m']['precision@200']} | {r['10m_same_area']['precision@200']} | "
                  f"{len(d['10m_only'])} / {len(d['40m_only'])} / {d['both']} |")
    lists = "\n".join(f"- **{q}**: 10 m only: {', '.join(d['10m_only']) or 'none'}; 40 m only: {', '.join(d['40m_only']) or 'none'}"
                      for q, d in o["found_differences_top200_objects"].items())
    return ("## Is 10 m better than 40 m? (OSM, exact search over the subset area)\n\n"
            f"{o['queries']} queries; OSM features in the subset area: {o['osm_features_in_area']}.\n\n"
            + "\n".join(rows) + "\n\n" + "\n".join(pq) + "\n\nOSM features hit by the top 200 objects at 10 m "
            "(same area) but not at 40 m, and the reverse:\n\n" + lists)


def extrapolation() -> str | None:
    e = _load(DATA / "work" / "eval-k65536" / "eval.json")
    sub = _load(DATA / "subset.json")
    if not e or "latency" not in e:
        return None
    n = e["n_valid"]
    est = sub.get("conus_estimated_valid_cells") if sub else None
    rows = ["| share | cells / query | bytes / query | NVMe (this VM) | object storage 2 GB/s | 4 GB/s |", "|---|---|---|---|---|---|"]
    for s in SHARES:
        lat = e["latency"][s]
        scanned = float(np.median([e["per_query"][q][s]["scanned_share"] for q in e["per_query"]]))
        sub_bytes = scanned * n * 64
        gbps = sub_bytes / (lat["median_ms"] / 1000) / 1e9  # effective cold-ish scan rate measured on the subset
        cells = float(s) * US_CELLS
        b = cells * 64
        rows.append(f"| {float(s) * 100:g} % | {cells / 1e6:.0f} M | {b / 1e9:.1f} GB | {b / 1e9 / gbps:.1f} s "
                    f"(measured {gbps:.1f} GB/s) | {b / 2e9 + FIRST_BYTE_S:.1f} s | {b / 4e9 + FIRST_BYTE_S:.1f} s |")
    return ("## Extrapolation to the full US (k = 65,536 layout, v2)\n\n"
            f"~{US_CELLS / 1e9:.0f}B cells (the plan's figure; our l320-based over-estimate: {est:,}). Bytes = 64 per "
            "scanned cell (int8 vectors; ids only for the returned top K). NVMe: the effective scan rate measured on "
            f"the {n:,}-cell subset at the same share, scaled linearly in bytes [calc]; object storage: bytes / "
            f"bandwidth + {FIRST_BYTE_S} s first-byte latency for one wave of parallel range reads (one per probed "
            "cluster, contiguous) **[assumption]**. With k fixed, a cluster of the full US holds ~9x more cells than "
            "on the subset, so the same share means the same number of (larger) clusters.\n\n" + "\n".join(rows))


def main() -> None:
    parts = [f"# cluster10m run (v2: converged k-means)\n\nPrefix: `{V1}/` (v1 results at the root, v2 under `v2/`; "
             f"the v1 report is kept as `REPORT-v1-early-centroids.md`). Updated "
             f"{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}. The AlphaEarth Foundations Satellite Embedding "
             "dataset is produced by Google and Google DeepMind. Map data (c) OpenStreetMap contributors, ODbL.",
             "## Status (v2 steps)\n\n" + status_table(), "## Decisions (v2)\n\n" + DECISIONS]
    for label in LABELS:
        for f in (training, compare):
            s = f(label)
            if s:
                parts.append(s)
        a = _load(DATA / "work" / f"assign-{label}" / "assign.json")
        if a:
            parts.append(f"Assignment {label}: ef {a['ef']}, {a['cells_per_s_wall']:,} cells/s wall "
                         f"({a['wall_s'] / 60:.0f} min); grids `{BUCKET}/assign-{label}/grids/`.")
    for f in (osm, extrapolation):
        s = f()
        if s:
            parts.append(s)
    p1 = _load(DATA / "v1" / "step0-probe.json")
    sub = _load(DATA / "subset.json")
    a = _load(DATA / "work" / "assign-k65536" / "assign.json")
    if sub and a and sub.get("read_cells_per_s"):
        total = sub["conus_estimated_valid_cells"]
        h = max(total / sub["read_cells_per_s"], total / a["cells_per_s_assign"]) / 3600
        parts.append(f"## Assigning all CONUS cells (k = 65,536, v2 centroids)\n\n{total:,} cells (l320 estimate): read "
                     f"{sub['read_cells_per_s']:,} cells/s (v1 subset read), HNSW {a['cells_per_s_assign']:,} cells/s -> "
                     f"~{h:.1f} h on this VM (~${h * SPOT_USD_H:.0f} spot [calc]); a 192-vCPU machine ~{h / 3:.1f} h "
                     f"[assumption: linear in cores and parallel reads].")
    if p1:
        parts.append("v1 step 0 (sanity check) is in `REPORT-v1-early-centroids.md`.")
    (DATA / "REPORT.md").write_text("\n\n".join(parts) + "\n")


if __name__ == "__main__":
    main()
