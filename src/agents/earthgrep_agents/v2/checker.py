"""The Haiku checker (P32): implements api.Checker. One outlined image per place, five labels, sureness caps in code.

Per item: an image chip with the place outlined in yellow (earthgrep_tools.outlined_chip, through ChipSource), then
one Haiku call with structured output (label, seen, reason, instead). Haiku sees the concept card, the image and a
line on the image's source, sharpness and date, never the place's name, coordinates, tags or the expected count.
Code then caps the label by what the image can show (`cap_label`): too coarse for the thing's size, a partial
image, a "not visible" answer, or an old image of a fast-changing thing. Raw label and cap reason are kept.

The time checked (CheckRequest.year, year_from, direction): an older year is checked on an image taken within a year
of it (imagery_chip's `year`). A change check fetches two images, before (year_from) and after (year), and asks one
question about the pair (check_change_<direction>.md): did the place become the thing (gained) or stop being it
(lost) between them. If only one of the two comes, Haiku answers the plain question on that image, code turns it into
an answer about the change (`one_side`) and caps it (`one_image_cap`): one image cannot show a change.

Chips are fetched settings.vision_concurrency at a time (a slot is freed once the image is read), Haiku is called
settings.haiku_concurrency at a time; rate limits back off (chips: chips.ChipFetcher; Haiku: 429 retries). A started
check always finishes: an item that fails comes back with label None and `error`. One log line per check gives chip
ms, Haiku ms and 429s. Prompts are DRAFT files in v2/prompts/ (check_system.md, check_bias_<bias>.md,
check_change_<direction>.md).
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

from earthgrep.agent_schemas import (
    CHECK_SCORES,
    YEAR,
    CheckBias,
    CheckLabel,
    ConceptCard,
    Direction,
    LlmPurpose,
    Seen,
)
from earthgrep.runlog import get_logger
from earthgrep_agents.backends import ChipUnavailable, ToolError
from earthgrep_agents.chips import CHIP_MAX_M, CHIP_MIN_M, ChipFetcher, image_type, source_name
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
# A volatile thing on an image this many years from the year searched: no sure_no. 3, not 2: the newest NAIP is
# 2023, so at 2 every sure no on a 2025 search was capped (Linus 6 Nov: drop the cap for a 2-year-old photo).
OLD_IMAGE_YEARS = 3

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
        self, lon: float, lat: float, geometry: dict[str, Any] | None, size_m: float, px: int, year: int | None = None
    ) -> dict[str, Any]:
        """`year`: an image taken within a year of it (None: the newest)."""
        ...


def outlined(chips: ChipSource, item: CheckItem, size_m: float, px: int, year: int | None) -> Awaitable[dict[str, Any]]:
    """chips.outlined_chip for the item; `year` is passed only when set, so a source without it still works."""
    if year is None:
        return chips.outlined_chip(item.lon, item.lat, item.geometry, size_m, px)
    return chips.outlined_chip(item.lon, item.lat, item.geometry, size_m, px, year)


class ToolsChipSource:
    """ChipSource over earthgrep_tools (imagery router + overlay); chips are cached there for 24 h."""

    stores_chips = True

    async def outlined_chip(
        self, lon: float, lat: float, geometry: dict[str, Any] | None, size_m: float, px: int, year: int | None = None
    ) -> dict[str, Any]:
        import earthgrep_tools as t

        try:
            chip = await t.outlined_chip(lon, lat, geometry, size_m=size_m, px=px, year=year)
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
    typical size, else 600 m; within imagery_chip's 200-4,000 m."""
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


def _gsd(chip: dict[str, Any]) -> Any:
    return chip.get("effective_gsd_m") or chip.get("native_gsd_m") or chip.get("gsd_m")


# ---- caps ----------------------------------------------------------------------------------------------------------

_BY_SCORE = {v: k for k, v in CHECK_SCORES.items()}


def _year(captured: Any) -> int | None:
    if isinstance(captured, date):
        return captured.year
    m = re.match(r"(\d{4})", str(captured or ""))
    return int(m[1]) if m else None


def cap_label(
    raw: CheckLabel,
    seen: Seen | None,
    card: ConceptCard,
    chip: dict[str, Any],
    coarse_px: float = COARSE_PX,
    year: int | None = None,
) -> tuple[CheckLabel, str | None]:
    """The label code keeps, and why it differs from Haiku's (None if it does not). Sureness is capped when:
    the thing's smallest feature spans < coarse_px effective pixels (+-0.5; < INVISIBLE_PX: no "no" at all), the image
    is partial (+-0.5), Haiku could not see the thing (no "no"), or a volatile thing's image is OLD_IMAGE_YEARS or more
    from `year`, the year searched (default YEAR, the newest) (no sure_no)."""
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
    taken, searched = _year(chip.get("captured")), year or YEAR
    if card.volatile and taken is not None and abs(searched - taken) >= OLD_IMAGE_YEARS:
        neg_max = min(neg_max, 0.5)
        old = "too old" if taken < searched else "too new"
        why.append(f"image from {taken}, {old} for {searched} to rule out a fast-changing thing")
    s = CHECK_SCORES[raw]
    capped = min(s, pos_max) if s > 0 else max(s, -neg_max)
    if capped == s:
        return raw, None
    return _BY_SCORE[capped], "; ".join(why)


def weakest(caps: list[tuple[CheckLabel, str | None]]) -> tuple[CheckLabel, str | None]:
    """A change pair: the label of the image that allows the least sureness, with every image's cap reason."""
    label = min(caps, key=lambda c: abs(CHECK_SCORES[c[0]]))[0]
    why = "; ".join(dict.fromkeys(w for _, w in caps if w))
    return label, why or None


def flips(side: str, direction: Direction) -> bool:
    """The thing on the after image fits gained, on the before image it fits lost; the other two flip."""
    return (side == "after") != (direction == "gained")


def one_side(label: CheckLabel, side: str, direction: Direction) -> CheckLabel:
    """A change check with one image: "it is the thing on this image" as an answer about the change (the thing on
    the before image of a gained search says it did not become the thing: the answer flips)."""
    return _BY_SCORE[-CHECK_SCORES[label]] if flips(side, direction) else label


def one_image_cap(label: CheckLabel, missing: str, side: str = "after") -> tuple[CheckLabel, str | None]:
    """A yes from one image of the pair is capped: at likely_yes when only the after image came (it shows the end
    state), at unsure when only the before image came (it shows the start, not that anything changed). A "no" stays:
    one image can show that the place did not change that way."""
    most = 0.5 if side == "after" else 0.0
    if CHECK_SCORES[label] <= most:
        return label, None
    return _BY_SCORE[most], f"no {missing} image: one image cannot show the change"


# ---- the checker ---------------------------------------------------------------------------------------------------


def card_text(card: ConceptCard) -> str:
    lines = [f"Thing searched for: {card.label}", "Defining features:", *(f"- {f}" for f in card.features)]
    if card.look_alikes:
        lines.append("Look-alikes (NOT the thing): " + ", ".join(card.look_alikes))
    if card.typical_size_m:
        lines.append(f"Typical size: about {card.typical_size_m:g} m across")
    return "\n".join(lines)


def taken(captured: Any) -> str | None:
    """'2023-07' from a date or an ISO string; None when unknown."""
    if _year(captured) is None:
        return None
    return (captured.isoformat() if isinstance(captured, date) else str(captured))[:7]


OUTLINED = "The place is outlined in yellow (a yellow ring marks a point)."


def image_line(chip: dict[str, Any], size_m: float, name: str = "Image", result: bool = False) -> str:
    """result: the yellow box is a search result (often smaller than the thing; check_system.md, "Search results")."""
    src = str(chip.get("source") or "image")
    line = f"{name}: {source_name(src, taken(chip.get('captured')))}, {size_m:.0f} m wide"
    if chip.get("effective_gsd_m"):
        line += f", smallest visible detail about {float(chip['effective_gsd_m']):g} m"
    if when := taken(chip.get("captured")):
        line += f", taken {when}"
    box = "The yellow box marks a search result." if result else OUTLINED
    return f"{line}. North is up. {box}"


def bias_text(bias: CheckBias, exclude: list[str]) -> str:
    if bias is CheckBias.none:
        return ""
    text = _prompt(f"check_bias_{bias.value}")
    return text.replace("{exclude}", ", ".join(exclude) or "(none named)")


def change_text(direction: Direction, year_from: int, year: int) -> str:
    """The change question, added to the system prompt for a before/after pair."""
    return _prompt(f"check_change_{direction}").replace("{year_from}", str(year_from)).replace("{year}", str(year))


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


CENSORED = re.compile(r"censor|pixelat|blurr|mosaic", re.I)  # Haiku's reason on a censored chip (check_system.md)


def censored_unsure(v: CheckVerdict) -> bool:
    """Haiku could not decide and says the image is censored: worth one wider look (E1, 10 Nov 2026), and for a
    trusted example the source's word (tools.checking.lenient)."""
    return v.raw_label is CheckLabel.unsure and bool(v.reason and CENSORED.search(v.reason))


class HaikuChecker:
    """Implements api.Checker with the Meter (the only Anthropic client) and a ChipSource. `chip_store` keeps chips
    the source does not serve itself (fakes: Redis chip:{id}, where GET /api/v1/chips looks)."""

    def __init__(
        self,
        meter: Meter,
        chips: ChipSource,
        settings: AgentSettings,
        chip_store: ChipStore | None = None,
        system_prompt: str | None = None,
    ) -> None:
        self.meter, self.chips, self.s, self.chip_store = meter, chips, settings, chip_store
        self.model = settings.vision_model
        self.fetcher = ChipFetcher()
        self.system_prompt = system_prompt  # None: the packaged check_system.md (evals compare prompt variants)

    async def check(
        self, call: CallContext, req: CheckRequest, on_verdict: OnVerdict | None = None
    ) -> list[CheckVerdict]:
        call = dataclasses.replace(call, purpose=LlmPurpose.check)
        chip_sem = asyncio.Semaphore(self.s.vision_concurrency)
        llm_sem = asyncio.Semaphore(self.s.haiku_concurrency)
        sources: Counter[str] = Counter()  # imagery per check, in the log line (which source answered where)
        stats = {"chip_ms": 0, "haiku_ms": 0, "rate_limited": 0, "capped": 0, "errors": 0, "wide_px": 0,
                 "second_look": 0}  # fmt: skip
        system = self.system_prompt or _prompt("check_system")
        extra = bias_text(req.bias, req.exclude)
        retries0 = self.fetcher.retries
        t0 = time.monotonic()

        async def fetch(item: CheckItem, size: float, px: int, year: int | None) -> dict[str, Any]:
            want = None if year == YEAR else year  # the newest year: the newest image (NAIP, orthophotos), as before
            async with chip_sem:
                return await self.fetcher.run(
                    lambda: outlined(self.chips, item, size, px, want), time.monotonic() + CHIP_WAIT_S
                )

        async def images(item: CheckItem, size: float, px: int) -> list[tuple[str, int | None, dict[str, Any]]]:
            """(side, year, chip) per image: the one image, or for a change before and after (those that came)."""
            if not req.change:
                return [("image", req.year, await fetch(item, size, px, req.year))]
            sides = [("before", req.year_from), ("after", req.year)]
            got = await asyncio.gather(*(fetch(item, size, px, y) for _, y in sides), return_exceptions=True)
            for g in got:
                if isinstance(g, BaseException) and not isinstance(g, ChipUnavailable):
                    raise g  # a rate limit or failure: as for one image
            out = [(side, y, g) for (side, y), g in zip(sides, got, strict=True) if isinstance(g, dict)]
            if not out:
                raise next(g for g in reversed(got) if isinstance(g, ChipUnavailable))
            return out

        async def judge(item: CheckItem, size: float) -> CheckVerdict:
            """One image (or pair) of `size` metres, one Haiku answer, the caps."""
            t = time.monotonic()
            px = chip_pixels(size, self.s)
            shots = await images(item, size, px)
            stats["chip_ms"] += int((time.monotonic() - t) * 1000)
            stats["wide_px"] += px > self.s.chip_px
            if not self.chips.stores_chips and self.chip_store is not None:
                for _, _, c in shots:  # the app shows what was fetched (outlined)
                    await self.chip_store(str(c["chip_id"]), c["image_bytes"])
            shots = [(side, y, fit_for_haiku(c, size, self.s)) for side, y, c in shots]
            coarse = max((c for _, _, c in shots), key=lambda c: float(_gsd(c) or 0))
            src, gsd = str(coarse.get("source") or "") or None, _gsd(coarse)
            ids = {side: str(c["chip_id"]) for side, _, c in shots}
            when = {side: taken(c.get("captured")) for side, _, c in shots}
            main = "after" if "after" in ids else "image" if "image" in ids else "before"
            img: dict[str, Any] = {
                "image_source": src, "image_gsd_m": round(float(gsd), 2) if gsd else None,
                "chip_id": ids.get(main), "captured": when.get(main),
                "before_chip_id": ids.get("before"), "before_captured": when.get("before"),
            }  # fmt: skip
            sources[src or "?"] += 1
            pair = len(shots) == 2
            sys_text, lines = system, [image_line(shots[0][2], size, result=item.result)]
            if pair and req.direction and req.year_from and req.year:
                sys_text = f"{system}\n\n{change_text(req.direction, req.year_from, req.year)}"
                lines = [
                    image_line(c, size, f"Image {k} ({side}, {y})", item.result)
                    for k, (side, y, c) in enumerate(shots, 1)
                ]
            text = "\n\n".join(x for x in (card_text(req.card), *lines, extra) if x)
            async with llm_sem:
                th = time.monotonic()
                resp = await self._ask(call, sys_text, [c["image_bytes"] for _, _, c in shots], text, stats)
                stats["haiku_ms"] += int((time.monotonic() - th) * 1000)
            raw, seen, reason, instead = parse_answer(_content_text(resp))
            if raw is None:
                v = CheckVerdict(place_id=item.place_id, label=None, error="no usable answer", **img)
            else:
                cpx = self.s.check_coarse_px
                if pair:
                    label, why = weakest([cap_label(raw, seen, req.card, c, cpx, y) for _, y, c in shots])
                else:
                    side, y, c = shots[0]
                    label, why = cap_label(raw, seen, req.card, c, cpx, y)
                    if req.change and req.direction:  # the other image did not come: see one_side
                        if flips(side, req.direction):
                            instead = None
                        raw, label = one_side(raw, side, req.direction), one_side(label, side, req.direction)
                        other = f"before ({req.year_from})" if side == "after" else f"after ({req.year})"
                        label, why1 = one_image_cap(label, other, side)
                        why = "; ".join(w for w in (why, why1) if w) or None
                stats["capped"] += why is not None
                v = CheckVerdict(
                    place_id=item.place_id, label=label, raw_label=raw, cap_reason=why, reason=reason,
                    instead=instead, seen=seen, **img,
                )  # fmt: skip
            return v

        async def one(item: CheckItem) -> CheckVerdict:
            t = time.monotonic()
            size = chip_width(item, req.card)
            try:
                v = await judge(item, size)
                if self.s.check_censored_retry and not req.change and censored_unsure(v) and size < CHIP_MAX_M:
                    wide = min(2 * size, CHIP_MAX_M)  # a censored patch filled the image: look at its surroundings
                    again = await judge(item, wide)
                    stats["second_look"] += 1
                    if again.label is not None:
                        why = f"second look {wide:.0f} m wide: the {size:.0f} m image was censored and unsure"
                        again.cap_reason = f"{again.cap_reason}; {why}" if again.cap_reason else why
                        v = again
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
                   "sources": dict(sources), "year": req.year, "year_from": req.year_from, **stats},
        )  # fmt: skip
        return out

    async def chip(self, item: CheckItem, size_m: float, px: int, year: int | None = None) -> dict[str, Any]:
        """api.PlaceImages: the place's outlined image for the agent's own look, from the same chip source and
        rate-limit cooldown as the checks; a coarse source comes back at chip_px (fit_for_haiku)."""
        chip = await self.fetcher.run(
            lambda: outlined(self.chips, item, size_m, px, year), time.monotonic() + CHIP_WAIT_S
        )
        if not self.chips.stores_chips and self.chip_store is not None:
            await self.chip_store(str(chip["chip_id"]), chip["image_bytes"])
        return fit_for_haiku(chip, size_m, self.s)

    async def _ask(self, call: CallContext, system: str, images: list[bytes], text: str, stats: dict[str, int]) -> Any:
        blocks: list[dict[str, Any]] = [
            {"type": "image", "source": {"type": "base64", "media_type": image_type(im),
                                         "data": base64.b64encode(im).decode()}}
            for im in images
        ]  # fmt: skip
        params: dict[str, Any] = {
            "max_tokens": MAX_TOKENS,
            "system": system,
            "thinking": {"type": "disabled"},
            "output_config": {"format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
            "messages": [
                {
                    "role": "user",
                    "content": [*blocks, {"type": "text", "text": text}],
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
