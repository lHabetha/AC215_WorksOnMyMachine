"""`massgis_look` (Massachusetts agent, v2/agents.py): MassGIS's own aerial photos of points, for the years asked.

One image per point and year: MassGIS's original file on the search box NVMe first (POST /v1/massgis/chip,
earthgrep_search.massgis; the JP2 sets 2025, 2023, 2021, 2019, 2013/14, 2005), else MassGIS's public tile caches
(earthgrep_tools.massgis: every year, also the MrSID years 2008/09, 2001, 1990s, and while the copy is not done).
Images go back as image blocks after a caption each, like `look`, and count
against the same per-message cap (ctx.look_images, settings.look_max_images). Points outside Massachusetts or without
a photo come back with an `error` and no image.
"""

import asyncio
import base64
from typing import Any

from earthgrep.agent_schemas import ToolStatus
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import MassgisChipRequest
from earthgrep_agents.backends import SearchError
from earthgrep_agents.chips import image_type
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import MASSGIS_PER_CALL, MassgisImage, MassgisLookIn, MassgisLookOut, MassPoint

log = get_logger("agents")
PX = 768  # 120 m at 768 px = 0.16 m per output pixel, about the photos' own 15 cm
ORIGINAL_YEARS = {2025, 2023, 2021, 2019, 2013, 2005}  # the JP2 sets the search box can read (not the MrSID ones)


async def from_box(ctx: ToolContext, lon: float, lat: float, year: int, size_m: float) -> tuple[bytes, float] | None:
    """(JPEG, m per pixel) of MassGIS's original photo from the search box, or None (not there: use the web tiles)."""
    get = getattr(ctx.search, "massgis_chip", None)  # the HTTP client has it; test fakes may not
    if get is None or year not in ORIGINAL_YEARS:
        return None
    try:
        got = await get(MassgisChipRequest(lon=lon, lat=lat, year=year, size_m=size_m, px=PX))
    except SearchError as e:
        log.warning("massgis chip from the search box failed", extra={"run_id": ctx.run_id, "error": str(e)[:200]})
        return None
    if got is None:
        return None
    return base64.b64decode(got.jpeg_b64), got.m_per_px


def caption(n: int, im: MassgisImage) -> str:
    res = f" · {im.m_per_px:g} m per pixel" if im.m_per_px else ""
    return (f"Image {n}: {im.label} · MassGIS aerial {im.flight}{res} · {im.size_m:.0f} m wide · centre "
            f"{im.lat:.5f}, {im.lon:.5f}. North is up.")  # fmt: skip


class MassgisLookTool:
    name = "massgis_look"
    input_model = MassgisLookIn
    output_model = MassgisLookOut

    async def run(self, ctx: ToolContext, inp: MassgisLookIn) -> ToolResult:
        from earthgrep_tools import ToolError, massgis

        cap = min(ctx.settings.max_images, ctx.settings.look_max_images)
        left = max(0, cap - ctx.look_images)
        jobs = [(i, p, y) for i, p in enumerate(inp.points) for y in dict.fromkeys(inp.years)][:MASSGIS_PER_CALL]
        warnings: list[str] = []
        if len(inp.points) * len(set(inp.years)) > MASSGIS_PER_CALL:
            warnings.append(f"at most {MASSGIS_PER_CALL} images per call: the rest were left out")
        if len(jobs) > left:
            warnings.append(f"only {left} images left in this message")

        def label(i: int, p: MassPoint) -> str:
            return p.label or f"point {i + 1}"

        async def one(i: int, p: MassPoint, year: int) -> tuple[MassgisImage, bytes | None]:
            f = massgis.flight(year)
            base = MassgisImage(label=label(i, p), lon=p.lon, lat=p.lat, year=f.year, flight=f"{f.label} ({f.months})",
                                size_m=float(inp.size_m))  # fmt: skip
            boxed = await from_box(ctx, p.lon, p.lat, f.year, float(inp.size_m))
            if boxed is not None:
                return base.model_copy(update={"m_per_px": boxed[1], "source": "original"}), boxed[0]
            try:
                chip = await massgis.massgis_chip(p.lon, p.lat, year, size_m=inp.size_m, px=PX)
            except ToolError as e:
                return base.model_copy(update={"error": str(e)[:200]}), None
            if not chip.ok:
                return base.model_copy(update={"error": chip.reason}), None
            return base.model_copy(update={"m_per_px": chip.native_gsd_m, "source": "web"}), chip.png_bytes

        got = list(await asyncio.gather(*(one(*j) for j in jobs[:left])))
        images: list[MassgisImage] = []
        blocks: list[dict[str, Any]] = []
        for im, data in got:
            if data is not None:
                ctx.look_images += 1
                im.image = len(blocks) // 2 + 1
                blocks.append({"type": "text", "text": caption(im.image, im)})
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": image_type(data),
                                                           "data": base64.b64encode(data).decode()}})  # fmt: skip
            images.append(im)
        images += [MassgisImage(label=label(i, p), lon=p.lon, lat=p.lat, year=massgis.flight(y).year,
                                flight=massgis.flight(y).label, size_m=float(inp.size_m),
                                error="no images left in this message") for i, p, y in jobs[left:]]  # fmt: skip
        shown = sum(im.image is not None for im in images)
        if shown:
            status, nxt = ToolStatus.ok, "Say what you see on which image (flight year, m per pixel) and what changed."
        else:
            status, nxt = ToolStatus.error, "No image came: say so; check that the points are inside Massachusetts."
        out = MassgisLookOut(status=status, next=nxt, budget=await ctx.budget(), warnings=warnings, images=images,
                             images_left=max(0, cap - ctx.look_images))  # fmt: skip
        log.info("v2 massgis_look", extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "images": shown,
                                           "asked": len(jobs)})  # fmt: skip
        summary = f"{shown} MassGIS images: " + ", ".join(f"{im.label} {im.year}" for im in images if im.image)
        return ToolResult(output=out, summary=summary[:200], blocks=blocks)
