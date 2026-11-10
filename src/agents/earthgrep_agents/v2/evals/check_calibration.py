"""Experiment E3: check calibration. Haiku's labels (through the real HaikuChecker, prompts and caps) against OSM truth.

    ANTHROPIC_API_KEY=... uv run python -m earthgrep_agents.v2.evals.check_calibration [--n 30] [--repeat 20] \
        [--out e3.json]

Per concept: --n real places (OSM, the concept's tag) and --n look-alikes (OSM tags of things Haiku should reject),
each checked on its outlined NAIP chip at three sharpness levels: NAIP as served, 2 m and 10 m (the NAIP chip
resampled to that pixel size, reported to Haiku and the caps as that resolution; 10 m is labelled Sentinel-2).
--repeat places are checked twice at NAIP to measure how often Haiku gives the same label again.

Reports per sharpness level and label: how many places got it, the share that are real (precision of yes labels,
share of look-alikes for no labels), the raw labels before the caps, how often caps fired, and the cost from the
ledger rows. Needs internet (Overpass, NAIP) and an Anthropic key; costs about $0.002 per check.

Prompt experiments (10 Nov 2026, E1 censored imagery): the EU concepts `nuclear_fr` and `military_fr` run on the
national orthophotos (the "naip" level means "as served"; use --levels naip to skip the resampled levels); --points
also checks every real place as a point (a yellow ring at its centre, the Wikidata-example case); --check-system FILE
runs the checker with that system prompt instead of the packaged check_system.md, so two invocations compare an old
and a new prompt on the same (cached) chips.
"""

import argparse
import asyncio
import io
import json
import os
import random
import sys
import uuid
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from earthgrep.agent_schemas import CHECK_SCORES, CheckLabel, ConceptCard, LlmPurpose
from earthgrep.runlog import get_logger, run
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import CallContext, CheckItem, CheckRequest
from earthgrep_agents.v2.checker import HaikuChecker, ToolsChipSource

log = get_logger("check_calibration")
LEVELS: dict[str, float | None] = {"naip": None, "2m": 2.0, "10m": 10.0}


@dataclass(frozen=True)
class Concept:
    name: str
    card: ConceptCard
    region: str
    real: list[str]
    lookalike: list[str]
    min_area_m2: float = 0


CONCEPTS = (
    Concept("golf", ConceptCard(label="Golf course", features=["mown grass fairways", "sand bunkers",
            "small putting greens"], look_alikes=["parks", "cemeteries", "sports fields"], typical_size_m=800,
            min_feature_m=20), "US-MA", ["leisure=golf_course"], ["leisure=park", "landuse=cemetery"], 50_000),
    Concept("solar", ConceptCard(label="Solar farm", features=["rows of dark panels", "fenced rectangular field"],
            look_alikes=["greenhouses", "parking lots", "plowed fields"], typical_size_m=400, min_feature_m=10,
            volatile=True), "US-NC", ["plant:source=solar"], ["amenity=parking", "landuse=greenhouse_horticulture"],
            20_000),
    Concept("quarry", ConceptCard(label="Quarry", features=["bare rock or sand pit", "terraced benches",
            "haul roads"], look_alikes=["landfills", "construction sites"], typical_size_m=500, min_feature_m=20),
            "US-PA", ["landuse=quarry"], ["landuse=landfill", "landuse=construction"], 20_000),
    # EU, censored imagery (E1): the cards are the ones the agent wrote in the 9 Nov baseline
    Concept("nuclear_fr", ConceptCard(label="Nuclear power plant", features=[
            "large reactor buildings (domes or rectangular halls)", "cooling towers with steam plumes", "turbine halls",
            "next to river, lake or sea with switchyard and power lines"],
            look_alikes=["thermal power plants", "industrial plants", "chemical plants", "hydroelectric dams"],
            typical_size_m=800, min_feature_m=50), "FR", ["plant:source=nuclear"],
            ["plant:source=gas", "plant:source=coal", "landuse=industrial"], 50_000),
    Concept("military_fr", ConceptCard(label="Military base", features=[
            "fenced compound with barracks in rows", "parade ground, vehicle parks or hangars",
            "runways, firing ranges or bunkers nearby"], look_alikes=["industrial estates", "schools and campuses",
            "hospitals", "airports"], typical_size_m=2000, min_feature_m=30), "FR",
            ["military=base", "military=barracks", "military=airfield"], ["landuse=industrial", "amenity=university"],
            100_000),
)  # fmt: skip


class ResampledChips(ToolsChipSource):
    """The NAIP chip, resampled to `gsd` metres per pixel (then back to the chip size) and reported as that."""

    def __init__(self, gsd: float | None) -> None:
        self.gsd = gsd

    async def outlined_chip(
        self, lon: float, lat: float, geometry: dict[str, Any] | None, size_m: float, px: int, year: int | None = None
    ) -> dict[str, Any]:
        if year is None:
            chip = await super().outlined_chip(lon, lat, geometry, size_m, px)
        else:
            chip = await super().outlined_chip(lon, lat, geometry, size_m, px, year)
        if self.gsd is None:
            return chip
        from PIL import Image

        img = Image.open(io.BytesIO(chip["image_bytes"])).convert("RGB")
        small = max(8, round(size_m / self.gsd))
        img = img.resize((small, small), Image.Resampling.BOX).resize(img.size, Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        return chip | {
            "image_bytes": buf.getvalue(), "chip_id": f"{chip['chip_id']}-{self.gsd:g}m",
            "native_gsd_m": self.gsd, "effective_gsd_m": max(self.gsd, size_m / px),
            "source": "sentinel2" if self.gsd >= 10 else "aerial",
        }  # fmt: skip


async def places(c: Concept, n: int, seed: int) -> list[tuple[CheckItem, bool]]:
    """n real and n look-alike places with outlines from OSM (Overpass or PostGIS, as earthgrep_tools is set)."""
    import earthgrep_tools as t

    out: list[tuple[CheckItem, bool]] = []
    for tags, real in ((c.real, True), (c.lookalike, False)):
        res = await t.osm_find(tags, region=c.region, limit=min(200, 6 * n))
        ok = [p for p in res.places if p.geometry and (p.area_m2 or 0) >= c.min_area_m2]
        random.Random(seed).shuffle(ok)
        out += [(CheckItem(place_id=uuid.uuid4(), lon=p.lon, lat=p.lat, geometry=p.geometry), real) for p in ok[:n]]
    return out


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per level: per final label count and share real; raw-label counts; caps fired; unchecked."""
    out: dict[str, Any] = {}
    by_level: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_level[r["level"]].append(r)
    for level, rs in by_level.items():
        labels: dict[str, Any] = {}
        for lab in CheckLabel:
            got = [r for r in rs if r["label"] == lab.value]
            raw = [r for r in rs if r["raw_label"] == lab.value]
            labels[lab.value] = {
                "n": len(got),
                "share_real": round(sum(r["real"] for r in got) / len(got), 3) if got else None,
                "raw_n": len(raw),
                "raw_share_real": round(sum(r["real"] for r in raw) / len(raw), 3) if raw else None,
            }
        checked = [r for r in rs if r["label"]]
        yes = [r for r in checked if CHECK_SCORES[CheckLabel(r["label"])] > 0]
        real = [r for r in checked if r["real"]]
        out[level] = {
            "items": len(rs), "unchecked": len(rs) - len(checked), "capped": sum(bool(r["cap_reason"]) for r in rs),
            "precision_yes": round(sum(r["real"] for r in yes) / len(yes), 3) if yes else None,
            "recall_yes": round(sum(CHECK_SCORES[CheckLabel(r["label"])] > 0 for r in real) / len(real), 3)
            if real else None,
            "labels": labels,
        }  # fmt: skip
    return out


def as_points(items: list[tuple[CheckItem, bool]]) -> list[tuple[CheckItem, bool]]:
    """The same places without their outlines: a point example gets a ring at its centre and a chip of the card's
    typical size, which is how Wikidata examples are checked."""
    return [(CheckItem(place_id=uuid.uuid4(), lon=i.lon, lat=i.lat, geometry=None), real) for i, real in items]


async def calibrate(
    n: int,
    repeat: int,
    seed: int,
    concepts: tuple[Concept, ...] = CONCEPTS,
    levels: dict[str, float | None] = LEVELS,
    points: bool = False,
    system_prompt: str | None = None,
) -> dict[str, Any]:
    import anthropic

    from earthgrep_agents.v2.meter import AnthropicMeter, Ledger

    s = AgentSettings(_env_file=None)
    ledger = Ledger(None)
    meter = AnthropicMeter(anthropic.AsyncAnthropic().beta.messages, ledger)  # ty: ignore[invalid-argument-type]
    call = CallContext(user_id="e3", purpose=LlmPurpose.check, job_id=f"e3-{uuid.uuid4().hex[:8]}")
    rows: list[dict[str, Any]] = []
    for c in concepts:
        items = await places(c, n, seed)
        by_level = {level: (gsd, items) for level, gsd in levels.items()}
        if points:
            by_level["point"] = (None, as_points(items))  # the "point" level: as served, no outline
        truth = {str(i.place_id): real for _, lvl in by_level.values() for i, real in lvl}
        log.info("e3 places", extra={"concept": c.name, "real": sum(truth.values()), "items": len(items)})
        for level, (gsd, items) in by_level.items():
            checker = HaikuChecker(meter, ResampledChips(gsd), s, system_prompt=system_prompt)
            batch = [i for i, _ in items] + ([i for i, _ in items[:repeat]] if level == "naip" else [])
            verdicts = await checker.check(call, CheckRequest(card=c.card, items=batch))
            seen: set[str] = set()
            for v in verdicts:
                pid = str(v.place_id)
                rows.append({
                    "concept": c.name, "level": level if pid not in seen else "naip-repeat", "place_id": pid,
                    "real": truth[pid], "label": v.label.value if v.label else None,
                    "raw_label": v.raw_label.value if v.raw_label else None, "cap_reason": v.cap_reason,
                    "reason": v.reason, "error": v.error,
                })  # fmt: skip
                seen.add(pid)
    first = {(r["concept"], r["place_id"]): r["raw_label"] for r in rows if r["level"] == "naip"}
    again = [r for r in rows if r["level"] == "naip-repeat"]
    same = sum(first.get((r["concept"], r["place_id"])) == r["raw_label"] for r in again)
    return {
        "summary": summarize([r for r in rows if r["level"] != "naip-repeat"]),
        "by_concept": {c.name: summarize([r for r in rows if r["concept"] == c.name and r["level"] != "naip-repeat"])
                       for c in concepts},
        "repeat_same_label": round(same / len(again), 3) if again else None, "repeats": len(again),
        "cost_usd": round(sum(x.usd for x in ledger.rows), 4), "calls": len(ledger.rows), "rows": rows,
    }  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--repeat", type=int, default=20)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--concept", action="append")
    ap.add_argument("--levels", default=",".join(LEVELS), help="comma list of naip,2m,10m (naip = as served)")
    ap.add_argument("--points", action="store_true", help="also check every place as a point (no outline)")
    ap.add_argument("--check-system", metavar="FILE", help="checker system prompt to use instead of the packaged one")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is not set")
    concepts = tuple(c for c in CONCEPTS if not a.concept or c.name in a.concept)
    levels = {k: LEVELS[k] for k in a.levels.split(",") if k in LEVELS}
    system = Path(a.check_system).read_text() if a.check_system else None
    with run() as run_id:
        res = asyncio.run(calibrate(a.n, a.repeat, a.seed, concepts, levels, a.points, system))
        print(json.dumps({k: v for k, v in res.items() if k != "rows"} | {"run_id": run_id}, indent=1))
        if a.out:
            with open(a.out, "w") as f:
                json.dump(res | {"run_id": run_id}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
