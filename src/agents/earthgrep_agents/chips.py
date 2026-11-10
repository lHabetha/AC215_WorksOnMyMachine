"""Image chips for the vision model: how wide, where centred, the line that describes them, and fetching with a
shared rate-limit cooldown (moved out of harness.py, 29 Oct; the MS2 harness and the v2 checker both use them)."""

import asyncio
import math
import random
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from earthgrep_agents.backends import ChipUnavailable, ToolError, Tools
from earthgrep_agents.seeds import Place, Site

CHIP_RETRIES = 4  # waits ~2, 4, 8, 16 s (+ jitter) when the imagery provider rate-limits
CHIP_MIN_M, CHIP_MAX_M = 200, 4000  # imagery_chip's limits (4 km since 10 Nov 2026, E3: a 7 km airport outline
# showed farmland at its centre in a 2 km chip; at 1024 px a 4 km chip is 3.9 m per pixel, cap_label still applies)
RATE_LIMITED = re.compile(r"rate limit|\b429\b|\b403\b", re.I)
SOURCE_NAMES = {
    "naip": "aerial photo (NAIP)",
    "sentinel2": "Sentinel-2 satellite image",
    "esri": "Esri World Imagery (date unknown)",
}


def source_name(source: str | None, captured: object = None) -> str:
    """The source as the vision models read it; an Esri chip with a date is a Wayback release picked by that date."""
    if source == "esri" and captured:
        return "Esri World Imagery Wayback"
    return SOURCE_NAMES.get(source or "", source or "image")


def image_type(data: bytes) -> str:
    """Media type of chip bytes: earthgrep_tools sends JPEG since 29 Oct 2026, PNG before (and the fakes do)."""
    return "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"


def chip_size(target: Place | Site, typical_m: float | None) -> int:
    """Image width in metres when the model gives none. Result sites: 1.6 x their bbox (at least 300 m), and at least
    1.2 x the object's typical size, so a site that is only a fragment of a large object (an airport's runway end)
    still shows the whole object. Seeds with an outline: from their own area, as before. Points: the typical size
    (600 m when unknown)."""
    typical = 1.2 * typical_m if typical_m else 0.0
    if isinstance(target, Site):
        if target.bbox:
            w = (target.bbox[2] - target.bbox[0]) * 111_320 * math.cos(math.radians(target.lat))
            h = (target.bbox[3] - target.bbox[1]) * 110_540
            own = max(w, h) * 1.6
        else:
            own = math.sqrt(target.area_m2) * 1.6
        return int(min(max(own, 300, typical, CHIP_MIN_M), CHIP_MAX_M))
    if target.area_m2:
        return int(min(max(math.sqrt(target.area_m2) * 1.6, 300), CHIP_MAX_M))
    return int(min(max(typical or 600, CHIP_MIN_M), CHIP_MAX_M))


def image_note(chip: dict[str, Any], size_m: float) -> str:
    """One line for the vision model: how wide and how sharp the image is, so that it says "unsure" rather than "no"
    when the object is too small to see (a 10 m Sentinel-2 chip shows fields, not cars)."""
    what = SOURCE_NAMES.get(str(chip.get("source")), str(chip.get("source") or "image"))
    note = f"Image: {what}, {size_m:.0f} m wide"
    if chip.get("native_gsd_m"):
        note += f", {float(chip['native_gsd_m']):g} m per pixel"
    if chip.get("captured"):
        note += f", taken {str(chip['captured'])[:7]}"
    return note + "."


def chip_center(target: Place | Site, size_m: float) -> tuple[float, float]:
    """Where the image is centred: a result site's bbox centre when the image holds the whole bbox (merged sites
    can be long, and their best cell, the site's point, may sit at one end), else the place's own point."""
    if isinstance(target, Site) and target.bbox:
        w, s, e, n = target.bbox
        width = (e - w) * 111_320 * math.cos(math.radians(target.lat))
        height = (n - s) * 110_540
        if max(width, height) <= 0.9 * size_m:
            return (w + e) / 2, (s + n) / 2
    return target.lon, target.lat


class ChipFetcher:
    """imagery_chip with a cooldown shared by every fetch of one job. The imagery provider (Planetary Computer)
    answers bursts with 403/429 "rate limit": then every fetch waits (exponential backoff with jitter) and tries
    again, up to `retries` times, but never past `deadline` (a time.monotonic() value)."""

    def __init__(self, tools: Tools | None = None, retries: int = CHIP_RETRIES) -> None:
        self.tools, self.max_retries = tools, retries
        self.cooldown_until = 0.0
        self.retries = 0  # rate-limited attempts that were retried
        self.skipped = 0  # fetches given up because the wait would pass the deadline

    async def fetch(self, lon: float, lat: float, size_m: int, px: int, deadline: float) -> dict:
        tools = self.tools
        if tools is None:
            raise ValueError("ChipFetcher.fetch needs tools; use run() with your own fetch")
        return await self.run(lambda: tools.imagery_chip(lon, lat, size_m, px), deadline)

    async def run[T](self, fetch: Callable[[], Awaitable[T]], deadline: float) -> T:
        """Any chip fetch (fetch() raises ToolError on a rate limit) under the shared cooldown and retries."""
        for attempt in range(self.max_retries + 1):
            wait = self.cooldown_until - time.monotonic()
            if time.monotonic() + max(wait, 0) > deadline:
                self.skipped += 1
                raise ChipUnavailable("not checked: the imagery provider is rate-limiting us and time ran short")
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                return await fetch()
            except ToolError as e:
                if attempt == self.max_retries or not RATE_LIMITED.search(str(e)):
                    raise
                backoff = min(2.0 * 2**attempt, 20.0) * (1 + random.random() * 0.5)
                self.cooldown_until = max(self.cooldown_until, time.monotonic() + backoff)
                self.retries += 1
        raise AssertionError("unreachable")  # the last attempt returns or raises
