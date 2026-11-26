"""Quality gate of a recluster index build (step 15). Standard library only, so it runs on the data box's python3.

    python3 gate.py NEW_MANIFEST NEW_VERIFY LIVE_MANIFEST OUT_DIR [--dropped RO GR] [--min-objective 0.95]

Passes when all of these hold (each check is listed in gate.json with its numbers):
  structure   every region file's offsets tile the .bin (verify), sha256 of every file equals the manifest
  source      the sampled cells are byte-identical to the AEF COGs (verify)
  regions     the sampled cells lie inside their region polygon (verify)
  cells       every old region that is kept has exactly as many cells as in the live build (same tiles, same rule)
  objective   k-means mean cosine of the sample to its centroid >= --min-objective and >= live objective - 0.01
Recall@50 of the verify regions is reported, not gated: small regions fail on a scan fraction by design and pass
with the service's cell floor (docs/ms2/index-build.md).
"""

from __future__ import annotations  # the data box runs Python 3.9

import argparse
import json
from pathlib import Path


def objective(m: dict) -> float | None:
    hist = m.get("kmeans", {}).get("objective") or []
    return float(hist[-1]["objective_mean_cos"]) if hist else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("new_manifest", type=Path)
    ap.add_argument("new_verify", type=Path)
    ap.add_argument("live_manifest", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--dropped", nargs="*", default=["RO", "GR"])
    ap.add_argument("--min-objective", type=float, default=0.95)
    a = ap.parse_args()
    new, ver, live = (json.loads(p.read_text()) for p in (a.new_manifest, a.new_verify, a.live_manifest))
    checks: dict[str, dict] = {}

    mism = ver.get("sha256_mismatch", [])
    checks["structure"] = {
        "ok": bool(ver.get("structure")) and not mism,
        "regions": len(ver.get("structure", {})),
        "sha256_mismatch": len(mism),
    }
    src = ver.get("source_check", [])
    checks["source"] = {
        "ok": bool(src) and all(c.get("ok") for c in src),
        "cells": len(src),
        "identical": sum(bool(c.get("ok")) for c in src),
    }
    reg = ver.get("region_check", {})
    checks["regions"] = {
        "ok": bool(reg) and reg.get("outside_polygon", 1) == 0,
        "checked": reg.get("checked"),
        "outside_polygon": reg.get("outside_polygon"),
    }

    kept = {r: e for r, e in live["regions"].items() if r.split("-", 1)[0] not in set(a.dropped)}
    differ = {
        r: (e["cells"], new["regions"].get(r, {}).get("cells"))
        for r, e in kept.items()
        if new["regions"].get(r, {}).get("cells") != e["cells"]
    }
    added = sorted(set(new["regions"]) - set(live["regions"]))
    checks["cells"] = {
        "ok": not differ,
        "kept_regions": len(kept),
        "differ": dict(list(differ.items())[:20]),
        "differ_count": len(differ),
        "added_regions": len(added),
        "added_cells": sum(new["regions"][r]["cells"] for r in added),
        "cells_total_new": new["cells_total"],
        "cells_total_live": live["cells_total"],
    }
    o_new, o_live = objective(new), objective(live)
    checks["objective"] = {
        "ok": o_new is not None and o_new >= a.min_objective and (o_live is None or o_new >= o_live - 0.01),
        "new": o_new,
        "live": o_live,
        "min": a.min_objective,
    }
    recall = [
        {"region": t.get("region"), **{k: v for k, v in t.items() if k != "region"}} for t in ver.get("recall", [])
    ]
    ok = all(c["ok"] for c in checks.values())
    res = {
        "passed": ok,
        "build_id": new.get("build_id"),
        "live_build_id": live.get("build_id"),
        "checks": checks,
        "recall_info": recall,
    }
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "gate.json").write_text(json.dumps(res, indent=1))
    lines = [
        f"# Quality gate: {'PASSED' if ok else 'FAILED'}",
        "",
        f"build {res['build_id']} vs live {res['live_build_id']}",
        "",
        "| check | ok | numbers |",
        "|---|---|---|",
    ]
    for n, c in checks.items():
        nums = ", ".join(f"{k}={v}" for k, v in c.items() if k != "ok" and not isinstance(v, (dict, list)))
        lines.append(f"| {n} | {'yes' if c['ok'] else 'NO'} | {nums} |")
    (a.out / "gate.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
