"""From the DEV half only: the spread of measured against labelled sizes, and how often `none` is right.

    python size_and_none.py <labels.jsonl> <checks.jsonl> <calibration.json> [<results.jsonl>]   (updates the calibration)
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from calibrate import GROUP, ground, truth  # noqa: E402


def main(labels: str, checks: str, cal: str, results: str | None = None) -> None:
    t = truth(labels, "dev")
    ratio = []
    for v in map(json.loads, open(checks)):
        k = (v["cand"]["parcel_id"], v["cand"]["view"])
        g = ground(v["answer"], v["bounds"])
        if k not in t or g is None or v["answer"]["verdict"] != "real_change":
            continue
        if any(x <= 8 or x >= 992 for p in v["answer"]["outline"] for x in p):
            continue
        for c in t[k]["changes"]:
            same = GROUP.get(c["kind"], c["kind"]) == GROUP.get(v["answer"]["kind"], v["answer"]["kind"])
            if c["sure"] and c["kind"] == v["answer"]["kind"] and same and c["geom"].intersects(g) and c["geom"].area > 1:
                ratio.append((v["answer"]["kind"], g.area / c["geom"].area))
                break
    r = np.array([x[1] for x in ratio])
    e = np.abs(r - 1)
    print(f"sizes: {len(r)} matched, median ratio {np.median(r):.2f}, median error {np.median(e):.2f}, "
          f"within 30 % {np.mean(e <= 0.3):.2f}, 10th-90th percentile {np.percentile(r, 10):.2f}-{np.percentile(r, 90):.2f}")
    m = json.loads(Path(cal).read_text())
    # the true size given ours: 1 / ratio
    m["size_range"] = [round(float(1 / np.percentile(r, 90)), 2), round(float(1 / np.percentile(r, 10)), 2)]
    m["size_range"] = [min(m["size_range"][0], 0.9), max(m["size_range"][1], 1.1)]
    if results:
        st = {x["parcel_id"]: x for x in map(json.loads, open(results))}
        by: dict[str, dict] = {}
        for (pid, _), x in t.items():
            p = by.setdefault(pid, {"w": x["w"], "sure": False, "open": False})
            p["sure"] |= x["verdict"] == "change"
            p["open"] |= x["verdict"] == "unclear"
        for name, lo, hi in (("none, every pointer checked", 0.85, 1.0), ("none, a pointer was not checked", 0.0, 0.85)):
            rows = [p for pid, p in by.items() if pid in st and st[pid]["status"] == "none"
                    and lo <= st[pid]["confidence"] < hi + (hi == 1.0)]  # fmt: skip
            clear = [p for p in rows if p["sure"] or not p["open"]]
            w = np.array([p["w"] for p in clear])
            ok = np.array([not p["sure"] for p in clear])
            share = float((w * ok).sum() / w.sum()) if len(w) else float("nan")
            print(f"{name}: {len(rows)} dev properties, right {share:.3f} (weighted, {len(rows) - len(clear)} unclear left out)")
            if len(clear) >= 15:
                m["none_right" if lo else "none_right_open"] = round(share, 3)
    Path(cal).write_text(json.dumps(m, indent=1))
    print("size_range", m["size_range"], "none_right", m.get("none_right"), m.get("none_right_open"))


if __name__ == "__main__":
    main(*sys.argv[1:])
