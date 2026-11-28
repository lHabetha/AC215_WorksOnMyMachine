"""Haiku labels for the Ontario deforestation chat's places with the production checker, Esri on vs Sentinel-2 only.

    AGENT_CHECK_ESRI=1 ANTHROPIC_API_KEY=... uv run python label_check.py places.json --label esri --out esri.json
    AGENT_CHECK_ESRI=0 ANTHROPIC_API_KEY=... uv run python label_check.py places.json --label s2 --out s2.json

Same calls as the agent: find_examples' check of the 30 examples ("lost": the earlier year, 2020; the lenient rule for
OSM examples on coarse images, as check_places applies it) and the change check of the 100 round-1 results (2020 ->
2025, lost). HaikuChecker with ToolsChipSource, prompts and caps as packaged; no REDIS_URL, so images are fetched
fresh. Writes each place's label, raw label, cap reason, reason, image source and gsd, and the cost.
"""

import argparse
import asyncio
import json
import os
import time
import types
import uuid
from collections import Counter
from typing import Any

os.environ.pop("REDIS_URL", None)

import anthropic  # noqa: E402

from earthgrep.agent_schemas import ConceptCard, LlmPurpose, PlaceOrigin  # noqa: E402
from earthgrep_agents.settings import AgentSettings  # noqa: E402
from earthgrep_agents.v2.api import CallContext, CheckItem, CheckRequest  # noqa: E402
from earthgrep_agents.v2.checker import HaikuChecker, ToolsChipSource  # noqa: E402
from earthgrep_agents.v2.meter import AnthropicMeter, Ledger  # noqa: E402
from earthgrep_agents.v2.tools.checking import lenient  # noqa: E402


def item(row: list[float], result: bool) -> CheckItem:
    lon, lat, w, s, e, n = row
    ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
    return CheckItem(place_id=uuid.uuid4(), lon=lon, lat=lat, geometry={"type": "Polygon", "coordinates": [ring]},
                     result=result)  # fmt: skip


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("places")
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0, help="first N of each list (smoke test)")
    a = ap.parse_args()
    d = json.load(open(a.places))
    card = ConceptCard.model_validate(d["card"])
    s = AgentSettings(_env_file=None)
    ledger = Ledger(None)
    meter = AnthropicMeter(anthropic.AsyncAnthropic().beta.messages, ledger)  # ty: ignore[invalid-argument-type]
    checker = HaikuChecker(meter, ToolsChipSource(), s)
    call = CallContext(user_id="bench", purpose=LlmPurpose.check, job_id=f"bench-{uuid.uuid4().hex[:8]}")
    example_place = types.SimpleNamespace(origin=PlaceOrigin.example, source="osm")
    out: dict[str, Any] = {"label": a.label, "check_esri": os.environ.get("AGENT_CHECK_ESRI"), "phases": {}}
    for phase, rows, req_kw in (
        ("examples", d["examples"], {"year": d["year_from"]}),
        ("results", d["results"], {"year": d["year"], "year_from": d["year_from"], "direction": "lost"}),
    ):
        rows = rows[: a.limit] if a.limit else rows
        items = [item(r, phase == "results") for r in rows]
        t = time.monotonic()
        verdicts = await checker.check(call, CheckRequest(card=card, items=items, **req_kw))
        wall = time.monotonic() - t
        by_id = {v.place_id: v for v in verdicts}
        recs = []
        for i, it in enumerate(items):
            v = by_id[it.place_id]
            if phase == "examples" and s.check_lenient_examples:
                v = lenient(v, example_place)  # ty: ignore[invalid-argument-type]
            recs.append({
                "i": i, "lon": it.lon, "lat": it.lat, "label": v.label.value if v.label else None,
                "raw_label": v.raw_label.value if v.raw_label else None, "cap_reason": v.cap_reason,
                "reason": v.reason, "instead": getattr(v, "instead", None), "source": v.image_source,
                "gsd": v.image_gsd_m, "captured": str(v.captured) if v.captured else None,
                "before_captured": str(v.before_captured) if v.before_captured else None, "error": v.error, "ms": v.ms,
            })  # fmt: skip
        out["phases"][phase] = {
            "wall_s": round(wall, 1), "labels": dict(Counter(r["label"] for r in recs)),
            "sources": dict(Counter(r["source"] for r in recs)), "items": recs,
        }  # fmt: skip
        print(f"{a.label} {phase}: {wall:.1f} s; labels {out['phases'][phase]['labels']}; "
              f"sources {out['phases'][phase]['sources']}", flush=True)  # fmt: skip
    out["cost_usd"] = round(sum(x.usd for x in ledger.rows), 4)
    out["calls"] = len(ledger.rows)
    json.dump(out, open(a.out, "w"), indent=1, default=str)
    print(f"{a.label}: cost ${out['cost_usd']} over {out['calls']} calls", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
