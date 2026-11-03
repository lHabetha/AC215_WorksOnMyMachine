"""The Haiku checker (P32): implements api.Checker. One outlined image per place, five labels, sureness caps in code.

Per item: an image chip with the place outlined in yellow (earthgrep_tools.outlined_chip, through ChipSource), then
one Haiku call with structured output (label, seen, reason, instead). Haiku sees the concept card, the image and a
line on the image's source, sharpness and date, never the place's name, coordinates, tags or the expected count.
Code then caps the label by what the image can show (`cap_label`): too coarse for the thing's size, a partial
image, a "not visible" answer, or an old image of a fast-changing thing. Raw label and cap reason are kept.

Chips are fetched settings.vision_concurrency at a time (a slot is freed once the image is read), Haiku is called
settings.haiku_concurrency at a time; rate limits back off (chips: chips.ChipFetcher; Haiku: 429 retries). A started
check always finishes: an item that fails comes back with label None and `error`. One log line per check gives chip
ms, Haiku ms and 429s. Prompts are DRAFT files in v2/prompts/ (check_system.md, check_bias_<bias>.md).
"""

import asyncio
import base64
import dataclasses
import hashlib
import io
import json
import math
import random
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any, Protocol

import anthropic

from earthgrep.agent_schemas import CHECK_SCORES, YEAR, CheckBias, CheckLabel, ConceptCard, LlmPurpose, Seen
from earthgrep.runlog import get_logger
from earthgrep_agents.backends import ChipUnavailable, ToolError
from earthgrep_agents.chips import CHIP_MAX_M, CHIP_MIN_M, SOURCE_NAMES, ChipFetcher, image_type
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import CallContext, CheckItem, CheckRequest, CheckVerdict, Meter, OnVerdict

log = get_logger("agents")

PROMPTS = Path(__file__).parent / "prompts"
CHIP_WAIT_S = 120.0  # a chip waits at most this long for a rate-limited provider; then the item is unchecked
HAIKU_RETRIES = 3  # 429 / overloaded: waits ~2, 4, 8 s (+ jitter)
MAX_TOKENS = 300
FULL_COVERAGE = 0.95  # less imagery than this in the chip: a partial image
# The thing's smallest feature spans fewer pixels than this: at most likely (+-0.5). 5, not 8, since E3 (30 Oct
# 2026, evals.check_calibration): at 8, 2 km NAIP chips at 512 px (3.9 m pixels) capped 66 of 96 raw sure_yes that
# were 93 % right (golf and solar 100 %); at 5 that run keeps them, and 10 m (20 m feature = 2 px) stays capped.
COARSE_PX = 5.0  # default of AgentSettings.check_coarse_px (AGENT_CHECK_COARSE_PX)
INVISIBLE_PX = 2.0  # ... fewer than this: it cannot be seen, so no "no" either (unsure at most on the no side)
OLD_IMAGE_YEARS = 2  # a volatile thing on an image this many years older than YEAR: no sure_no

VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": [lab.value for lab in CheckLabel]},
        "seen": {"type": "string", "enum": [s.value for s in Seen]},
        "reason": {"type": "string"},
        "instead": {"type": "string"},
    },
    "required": ["label", "seen", "reason", "instead"],
    "additionalProperties": False,
}

_COMMENT = re.compile(r"<!--.*?-->\s*", re.S)


@cache
def _prompt(name: str) -> str:
    return _COMMENT.sub("", (PROMPTS / f"{name}.md").read_text()).strip()


@cache
def prompt_version() -> str:
    """Hash of every checker prompt file: stored with each label, so a changed prompt shows in the data."""
    h = hashlib.sha256()
    for p in sorted(PROMPTS.glob("check_*.md")):
        h.update(p.name.encode() + p.read_bytes())
    return f"check-{h.hexdigest()[:10]}"


# ---- chips ---------------------------------------------------------------------------------------------------------


class ChipSource(Protocol):
    """An outlined chip as a dict: chip_id, image_bytes, source, gsd_m, native_gsd_m, effective_gsd_m, captured
    (date or ISO string or None), coverage. Raises ChipUnavailable (no imagery) or ToolError (rate limit, failure).
    `stores_chips`: chips are served by GET /api/v1/chips/{id} without the checker storing them."""

    stores_chips: bool

    async def outlined_chip(
        self, lon: float, lat: float, geometry: dict[str, Any] | None, size_m: float, px: int
    ) -> dict[str, Any]: ...


class ToolsChipSource:
    """ChipSource over earthgrep_tools (imagery router + overlay); chips are cached there for 24 h."""

    stores_chips = True

    async def outlined_chip(
        self, lon: float, lat: float, geometry: dict[str, Any] | None, size_m: float, px: int
    ) -> dict[str, Any]:
        import earthgrep_tools as t

        try:
            chip = await t.outlined_chip(lon, lat, geometry, size_m=size_m, px=px)
        except t.ToolError as e:
            raise ToolError(str(e)) from e
        if not chip.ok or chip.png_bytes is None:
            raise ChipUnavailable(chip.reason or "no aerial image here")
        return chip.model_dump(exclude={"png_bytes"}) | {
            "image_bytes": chip.png_bytes,
            "effective_gsd_m": t.effective_gsd_m(chip),
        }


def _extent_m(geometry: dict[str, Any] | None, lat: float) -> float | None:
    """Largest side of the geometry's bbox in metres (None for points and missing geometry)."""
    if not geometry or geometry.get("type") not in ("Polygon", "MultiPolygon", "LineString", "MultiLineString"):
        return None
    flat: list[Any] = geometry.get("coordinates") or []
    nested = (list, tuple)  # osm_pg outlines come from shapely's mapping(): nested tuples
    while flat and isinstance(flat[0], nested) and flat[0] and isinstance(flat[0][0], nested):
        flat = [pt for part in flat for pt in part]
    if not flat:
        return None
    xs, ys = [float(p[0]) for p in flat], [float(p[1]) for p in flat]
    w = (max(xs) - min(xs)) * 111_320 * math.cos(math.radians(lat))
    return max(w, (max(ys) - min(ys)) * 110_540)


def chip_width(item: CheckItem, card: ConceptCard) -> int:
    """Image width in metres: the item's own size_m, else 1.6 x its outline (at least 300 m), else 1.2 x the card's
    typical size, else 600 m; within imagery_chip's 200-2,000 m."""
    if item.size_m:
        w = item.size_m
    elif (ext := _extent_m(item.geometry, item.lat)) is not None:
        w = max(ext * 1.6, 300.0, 1.2 * (card.typical_size_m or 0))
    else:
        w = 1.2 * card.typical_size_m if card.typical_size_m else 600.0
    return int(min(max(w, CHIP_MIN_M), CHIP_MAX_M))


COARSE_SOURCE_M = 5.0  # a source this coarse gains nothing from wide-chip pixels: shrink to chip_px for Haiku


def chip_pixels(size_m: float, s: AgentSettings) -> int:
    """Pixels to fetch: chip_px_wide for chips wider than chip_wide_m (Linus, 30 Oct: 1024 px above ~1 km)."""
    return s.chip_px_wide if size_m > s.chip_wide_m else s.chip_px


def fit_for_haiku(chip: dict[str, Any], size_m: float, s: AgentSettings) -> dict[str, Any]:
    """A wide chip from a coarse source (Sentinel-2) back at chip_px: the extra pixels hold no detail, only tokens."""
    native = chip.get("native_gsd_m")
    if not native or float(native) < COARSE_SOURCE_M or (chip.get("px") or 0) <= s.chip_px:
        return chip
    from PIL import Image

    img = (
        Image.open(io.BytesIO(chip["image_bytes"]))
        .convert("RGB")
        .resize((s.chip_px, s.chip_px), Image.Resampling.LANCZOS)
    )
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    eff = max(float(native), size_m / s.chip_px)
    return chip | {"image_bytes": buf.getvalue(), "px": s.chip_px, "effective_gsd_m": round(eff, 3)}


# ---- caps ----------------------------------------------------------------------------------------------------------

_BY_SCORE = {v: k for k, v in CHECK_SCORES.items()}


def _year(captured: Any) -> int | None:
    if isinstance(captured, date):
        return captured.year
    m = re.match(r"(\d{4})", str(captured or ""))
    return int(m[1]) if m else None


def cap_label(
    raw: CheckLabel, seen: Seen | None, card: ConceptCard, chip: dict[str, Any], coarse_px: float = COARSE_PX
) -> tuple[CheckLabel, str | None]:
    """The label code keeps, and why it differs from Haiku's (None if it does not). Sureness is capped when:
    the thing's smallest feature spans < coarse_px effective pixels (+-0.5; < INVISIBLE_PX: no "no" at all), the image
    is partial (+-0.5), Haiku could not see the thing (no "no"), or a volatile thing's image is OLD_IMAGE_YEARS or more
    older than YEAR (no sure_no)."""
    pos_max, neg_max, why = 1.0, 1.0, []
    gsd = chip.get("effective_gsd_m") or chip.get("native_gsd_m") or chip.get("gsd_m")
    feature = card.min_feature_m or card.typical_size_m
    if feature and gsd:
        px = feature / float(gsd)
        if px < coarse_px:
            pos_max, neg_max = min(pos_max, 0.5), min(neg_max, 0.5)
            why.append(f"image too coarse: a {feature:g} m feature is {px:.1f} px at {float(gsd):g} m")
        if px < INVISIBLE_PX:
            neg_max = 0.0
    cov = chip.get("coverage")
    if cov is not None and float(cov) < FULL_COVERAGE:
        pos_max, neg_max = min(pos_max, 0.5), min(neg_max, 0.5)
        why.append(f"partial image ({float(cov):.0%} covered)")
    if seen is Seen.not_visible and neg_max > 0:
        neg_max = 0.0
        why.append("not visible at this sharpness: cannot say no")
    year = _year(chip.get("captured"))
    if card.volatile and year is not None and YEAR - year >= OLD_IMAGE_YEARS:
        neg_max = min(neg_max, 0.5)
        why.append(f"image from {year}: too old to rule out a fast-changing thing")
    s = CHECK_SCORES[raw]
    capped = min(s, pos_max) if s > 0 else max(s, -neg_max)
    if capped == s:
        return raw, None
    return _BY_SCORE[capped], "; ".join(why)


# ---- the checker ---------------------------------------------------------------------------------------------------


def card_text(card: ConceptCard) -> str:
    lines = [f"Thing searched for: {card.label}", "Defining features:", *(f"- {f}" for f in card.features)]
    if card.look_alikes:
        lines.append("Look-alikes (NOT the thing): " + ", ".join(card.look_alikes))
    if card.typical_size_m:
        lines.append(f"Typical size: about {card.typical_size_m:g} m across")
    return "\n".join(lines)


def image_line(chip: dict[str, Any], size_m: float) -> str:
    src = str(chip.get("source") or "image")
    line = f"Image: {SOURCE_NAMES.get(src, src)}, {size_m:.0f} m wide"
    if chip.get("effective_gsd_m"):
        line += f", smallest visible detail about {float(chip['effective_gsd_m']):g} m"
    captured = chip.get("captured")
    if _year(captured) is not None:
        line += f", taken {(captured.isoformat() if isinstance(captured, date) else str(captured))[:7]}"
    return line + ". North is up. The place is outlined in yellow (a yellow ring marks a point)."


def bias_text(bias: CheckBias, exclude: list[str]) -> str:
    if bias is CheckBias.none:
        return ""
    text = _prompt(f"check_bias_{bias.value}")
    return text.replace("{exclude}", ", ".join(exclude) or "(none named)")


def _content_text(resp: Any) -> str:
    blocks = resp.get("content", []) if isinstance(resp, dict) else getattr(resp, "content", [])
    out = []
    for b in blocks:
        kind = b.get("type") if isinstance(b, dict) else getattr(b, "type", None)
        if kind == "text":
            out.append(b.get("text", "") if isinstance(b, dict) else b.text)
    return "".join(out)


def parse_answer(text: str) -> tuple[CheckLabel | None, Seen | None, str | None, str | None]:
    """(label, seen, reason, instead) from Haiku's JSON; label None when the answer is not usable."""
    m = re.search(r"\{.*\}", text, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        d = {}
    try:
        label = CheckLabel(d.get("label"))
    except ValueError:
        return None, None, None, None
    try:
        seen = Seen(d.get("seen"))
    except ValueError:
        seen = None
    reason = str(d.get("reason") or "")[:300] or None
    instead = str(d.get("instead") or "").strip()[:80] or None
    return label, seen, reason, instead if label in (CheckLabel.likely_no, CheckLabel.sure_no) else None


ChipStore = Callable[[str, bytes], Awaitable[None]]


class HaikuChecker:
    """Implements api.Checker with the Meter (the only Anthropic client) and a ChipSource. `chip_store` keeps chips
    the source does not serve itself (fakes: Redis chip:{id}, where GET /api/v1/chips looks)."""

    def __init__(
        self, meter: Meter, chips: ChipSource, settings: AgentSettings, chip_store: ChipStore | None = None
    ) -> None:
        self.meter, self.chips, self.s, self.chip_store = meter, chips, settings, chip_store
        self.model = settings.vision_model
        self.fetcher = ChipFetcher()

    async def check(
        self, call: CallContext, req: CheckRequest, on_verdict: OnVerdict | None = None
    ) -> list[CheckVerdict]:
        call = dataclasses.replace(call, purpose=LlmPurpose.check)
        chip_sem = asyncio.Semaphore(self.s.vision_concurrency)
        llm_sem = asyncio.Semaphore(self.s.haiku_concurrency)
        sources: Counter[str] = Counter()  # imagery per check, in the log line (which source answered where)
        stats = {"chip_ms": 0, "haiku_ms": 0, "rate_limited": 0, "capped": 0, "errors": 0, "wide_px": 0}
        system = _prompt("check_system")
        extra = bias_text(req.bias, req.exclude)
        retries0 = self.fetcher.retries
        t0 = time.monotonic()

        async def one(item: CheckItem) -> CheckVerdict:
            t = time.monotonic()
            size = chip_width(item, req.card)
            px = chip_pixels(size, self.s)
            try:
                async with chip_sem:
                    chip = await self.fetcher.run(
                        lambda: self.chips.outlined_chip(item.lon, item.lat, item.geometry, size, px),
                        time.monotonic() + CHIP_WAIT_S,
                    )
                stats["chip_ms"] += int((time.monotonic() - t) * 1000)
                stats["wide_px"] += px > self.s.chip_px
                stored: bytes = chip["image_bytes"]  # the app shows what was fetched (outlined)
                chip = fit_for_haiku(chip, size, self.s)
                data: bytes = chip["image_bytes"]
                src = str(chip.get("source") or "") or None
                gsd = chip.get("effective_gsd_m") or chip.get("native_gsd_m") or chip.get("gsd_m")
                img: dict[str, Any] = {"image_source": src, "image_gsd_m": round(float(gsd), 2) if gsd else None}
                sources[src or "?"] += 1
                if not self.chips.stores_chips and self.chip_store is not None:
                    await self.chip_store(str(chip["chip_id"]), stored)
                text = "\n\n".join(x for x in (card_text(req.card), image_line(chip, size), extra) if x)
                async with llm_sem:
                    th = time.monotonic()
                    resp = await self._ask(call, system, data, text, stats)
                    stats["haiku_ms"] += int((time.monotonic() - th) * 1000)
                raw, seen, reason, instead = parse_answer(_content_text(resp))
                if raw is None:
                    v = CheckVerdict(
                        place_id=item.place_id,
                        label=None,
                        chip_id=str(chip["chip_id"]),
                        error="no usable answer",
                        **img,
                    )
                else:
                    label, why = cap_label(raw, seen, req.card, chip, self.s.check_coarse_px)
                    stats["capped"] += why is not None
                    v = CheckVerdict(
                        place_id=item.place_id, label=label, raw_label=raw, cap_reason=why, reason=reason,
                        instead=instead, seen=seen, chip_id=str(chip["chip_id"]), **img,
                    )  # fmt: skip
            except (ChipUnavailable, ToolError) as e:
                v = CheckVerdict(place_id=item.place_id, label=None, error=str(e)[:300])
            except Exception as e:  # a started check always finishes: this item stays unchecked
                log.warning("check item failed", extra={"job_id": call.job_id, "error": repr(e)[:300]})
                v = CheckVerdict(place_id=item.place_id, label=None, error=f"check failed: {type(e).__name__}")
            v.ms = int((time.monotonic() - t) * 1000)
            stats["errors"] += v.label is None
            if on_verdict is not None:
                await on_verdict(v)
            return v

        out = list(await asyncio.gather(*(one(it) for it in req.items)))
        log.info(
            "check done",
            extra={"job_id": call.job_id, "search_id": str(call.search_id), "items": len(out), "bias": req.bias.value,
                   "model": self.model, "ms": int((time.monotonic() - t0) * 1000),
                   "chip_retries": self.fetcher.retries - retries0, "prompt_version": prompt_version(),
                   "sources": dict(sources), **stats},
        )  # fmt: skip
        return out

    async def chip(self, item: CheckItem, size_m: float, px: int) -> dict[str, Any]:
        """api.PlaceImages: the place's outlined image for the agent's own look, from the same chip source and
        rate-limit cooldown as the checks; a coarse source comes back at chip_px (fit_for_haiku)."""
        chip = await self.fetcher.run(
            lambda: self.chips.outlined_chip(item.lon, item.lat, item.geometry, size_m, px),
            time.monotonic() + CHIP_WAIT_S,
        )
        if not self.chips.stores_chips and self.chip_store is not None:
            await self.chip_store(str(chip["chip_id"]), chip["image_bytes"])
        return fit_for_haiku(chip, size_m, self.s)

    async def _ask(self, call: CallContext, system: str, image: bytes, text: str, stats: dict[str, int]) -> Any:
        params: dict[str, Any] = {
            "max_tokens": MAX_TOKENS,
            "system": system,
            "thinking": {"type": "disabled"},
            "output_config": {"format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": image_type(image),
                                "data": base64.b64encode(image).decode(),
                            },
                        },
                        {"type": "text", "text": text},
                    ],
                }
            ],
        }
        for attempt in range(HAIKU_RETRIES + 1):
            try:
                return await self.meter.create(call, model=self.model, **params)
            except anthropic.NotFoundError:
                if self.model == self.s.vision_fallback_model:
                    raise
                log.warning("check model not found, falling back", extra={"model": self.model})
                self.model = self.s.vision_fallback_model
            except (anthropic.RateLimitError, anthropic.InternalServerError) as e:
                stats["rate_limited"] += isinstance(e, anthropic.RateLimitError)
                if attempt == HAIKU_RETRIES:
                    raise
                await asyncio.sleep(2.0 * 2**attempt * (1 + random.random() * 0.5))
        return await self.meter.create(call, model=self.model, **params)
