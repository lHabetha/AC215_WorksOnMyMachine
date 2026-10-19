"""REPORT.md of the cluster10m run, rebuilt from the result files after every step (numbers only from files).

    python -m c10.report
"""

import json
import time
from pathlib import Path

from c10.common import BUCKET, DATA

SPOT_USD_H = 1.74  # c4d-highmem-64-lssd spot, us-central1 (bench-40m README, Oct 2026) [calc, verify]
DEVIATIONS = """\
- Sample windows: whole 1024x1024 blocks instead of ~32 windows of 128x128 per tile. The COGs store one
  1024x1024 block per band, so a 128x128 window costs the same 64 block reads as a whole block; blocks are chosen
  at random per tile, weighted by their valid share (l320 layer), and each tile's quota is drawn uniformly from the
  valid cells of its blocks. Blocks per tile: see step 1.
- k-means assignment step through HNSW (FAISS IndexHNSWFlat, efSearch in train.json), not brute force: with
  inner dimension 64 the brute-force step is memory-bound (step 0: ~40k points/s at k = 65,536, ~41 min per
  iteration on 100M points). All 100M points are used (max_points_per_centroid = n // k + 1); HNSW vs brute force
  agreement on 1M sample points is in each train.json.
- No 14 h cap (owner, 16 Oct): steps 5 and 6 run regardless of time; a dead-man shutdown stays armed as a backstop
  against hangs (see STATUS), and the pipeline shuts the VM down when it ends.
- Subset size: as many tiles as fit in 80 % of the SSD array (each tile needs its 4.3 GB layer file plus ~100 B per
  valid cell for assignments and the cluster-ordered copy), not every 6th tile of 1,532 (that would not fit).
- Query set seeds-v2 (38 queries); seeds whose 10 m cell is masked are dropped (exact/seeds-10m.json).
"""


def _load(p: Path) -> dict | None:
    return json.loads(p.read_text()) if p.exists() else None


def status_table() -> str:
    rows = ["| step | status | start (UTC) | end (UTC) | minutes |", "|---|---|---|---|---|"]
    for f in sorted((DATA / "steps").glob("*.json")):
        s = json.loads(f.read_text())
        mins = round((s.get("end", time.time()) - s["start"]) / 60, 1)
        fmt = lambda t: time.strftime("%m-%d %H:%M", time.gmtime(t)) if t else ""  # noqa: E731
        rows.append(f"| {f.stem} | {s['status']} | {fmt(s['start'])} | {fmt(s.get('end'))} | {mins} |")
    return "\n".join(rows)


def recall_table(ev: dict) -> str:
    rows = ["| share scanned | clusters (median) | recall@50 mean / median / min | recall@1000 mean / median / min |"
            " latency median / p90 ms |", "|---|---|---|---|---|"]
    lat = ev.get("latency", {})
    for s, v in ev["summary"].items():
        r50, r1k = v["recall@50"], v["recall@1000"]
        l = lat.get(s, {})
        rows.append(f"| {float(s) * 100:g} % | {v['clusters_median']} | {r50['mean']} / {r50['median']} / {r50['min']} |"
                    f" {r1k['mean']} / {r1k['median']} / {r1k['min']} | {l.get('median_ms', '')} / {l.get('p90_ms', '')} |")
    return "\n".join(rows)


def main() -> None:
    parts = [f"# cluster10m run\n\nBucket prefix: `{BUCKET}/`. Updated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}."
             " The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.",
             "## Status\n\n" + status_table(), "## Deviations from the plan\n\n" + DEVIATIONS]
    probe = _load(DATA / "step0-probe.json")
    if probe:
        parts.append("## Step 0: sanity check\n\n```json\n" + json.dumps(probe, indent=1) + "\n```")
    sample = _load(DATA / "sample" / "sample.json")
    if sample:
        parts.append("## Step 1: sample\n\n```json\n" + json.dumps(sample, indent=1) + "\n```\nFiles: "
                     f"`{BUCKET}/sample/sample-int8.npy`, `sample-ids.npy` (tile no. in the CONUS list, row, col), "
                     "`sub-25000000.npy` (indices of the 25M sub-sample), `tiles.json` (blocks read per tile).")
    for d in sorted(DATA.glob("train-*")):
        t = _load(d / "train.json")
        if t:
            short = {k: v for k, v in t.items() if k != "iterations"}
            objs = [round(i["obj"]) for i in t["iterations"]]
            parts.append(f"## Training `{d.name}`\n\nCentroids: `{BUCKET}/{d.name}/centroids-k{t['k']}.npy`\n\n```json\n"
                         + json.dumps(short, indent=1) + f"\n```\nObjective per iteration: {objs}")
    sub = _load(DATA / "subset.json")
    if sub:
        parts.append("## Step 3: subset\n\n```json\n" + json.dumps({k: v for k, v in sub.items() if k not in
                     ("tiles", "zones", "conus_index")}, indent=1) + "\n```")
    ex = _load(DATA / "exact.json")
    if ex:
        parts.append("## Exact reference\n\n```json\n" + json.dumps(ex, indent=1) + "\n```")
    for d in sorted((DATA / "work").glob("assign-*")):
        a = _load(d / "assign.json")
        if a:
            parts.append(f"## Assignment `{d.name}`\n\nGrids: `{BUCKET}/{d.name}/grids/` + manifest.json\n\n```json\n"
                         + json.dumps(a, indent=1) + "\n```")
            lay = _load(DATA / "work" / f"layout-{a['label']}" / "layout.json")
            if lay:
                parts.append("Cluster-ordered copy:\n\n```json\n" + json.dumps(lay, indent=1) + "\n```")
    for d in sorted((DATA / "work").glob("eval-*")):
        e = _load(d / "eval.json")
        if e:
            parts.append(f"## Recall `{d.name}` (k = {e['k']}, {e['queries']} queries, {e['n_valid']:,} cells)\n\n"
                         + recall_table(e) + "\n\nCluster sizes: ```" + json.dumps(e["sizes"]) + "```")
    a65 = _load(DATA / "work" / "assign-k65536" / "assign.json")
    if a65 and sub and sub.get("read_cells_per_s"):
        total = sub["conus_estimated_valid_cells"]
        rd, asg = sub["read_cells_per_s"], a65["cells_per_s_assign"]
        h_read, h_asg = total / rd / 3600, total / asg / 3600
        h = max(h_read, h_asg)
        parts.append(
            "## Extrapolation: assigning all CONUS 10 m cells (k = 65,536)\n\n"
            f"Valid cells (l320 estimate x 1024, an over-estimate): {total:,}. Read+decode from GCS {rd:,} cells/s "
            f"(step 3a, {sub['workers']} workers) -> {h_read:.1f} h; HNSW assignment {asg:,} cells/s (ef "
            f"{a65['ef']}) -> {h_asg:.1f} h. Overlapped, the slower one sets the pace: ~{h:.1f} h on this VM, "
            f"~${h * SPOT_USD_H:.0f} at ${SPOT_USD_H}/h spot [calc]. On a 192-vCPU machine **[assumption]**: "
            f"assignment scales with cores (x3) and reads with parallel requests if its network allows -> "
            f"~{h / 3:.1f} h; cost at 3x the hourly price is about the same total (${h * SPOT_USD_H:.0f}) [calc].")
    (DATA / "REPORT.md").write_text("\n\n".join(parts) + "\n")


if __name__ == "__main__":
    main()
