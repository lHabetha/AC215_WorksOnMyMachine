"""The agent harness: one job = one user query (docs/ms2/agent-contracts.md, "The pipeline").

Own loop on the Anthropic Messages API: the orchestrator model (AGENT_MODEL) plans, finds seeds with tools, has them
checked by the vision model (VISION_MODEL, in parallel, it only gets verdicts back), builds the query vector, searches,
checks the results and calls `finish`. Every step appends job events for the frontend. Budgets (steps, images, USD,
time, result cap) are enforced here, not left to the model: near a limit the model is told to finish, at the limit
the harness finishes itself with what it has.

History is append-only (assistant content is sent back unchanged, tool results are new user turns), which keeps the
prompt cache valid and satisfies the preserved-thinking check of current models."""

import asyncio
import base64
import contextlib
import json
import math
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any

import anthropic
import numpy as np
from pydantic import BaseModel, Field, ValidationError
from redis.asyncio import Redis

from earthgrep import jobs as store
from earthgrep.regions import us_region_ids, us_states
from earthgrep.runlog import get_logger
from earthgrep_agents import prompts
from earthgrep_agents.backends import LLM, ChipUnavailable, LLMUnavailable, Search, SearchError, ToolError, Tools
from earthgrep_agents.pricing import cost_usd, usage_tokens
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.trace import Trace, prompt_version

log = get_logger("agents")
STATE_NAMES = {r["id"]: r["name"] for r in us_states()} | {"US": "the contiguous US"}
VISION_TOKENS_PER_IMAGE = {"input": 1200, "output": 80}  # [calc] one 512 px chip + prompt + verdict; budgeting only
MAX_ORCH_TOKENS = 16000
OSM_TIMEOUT_S = 60  # public Overpass: a broad tag over a large state can take minutes
CHIP_RETRIES = 4  # waits ~2, 4, 8, 16 s (+ jitter) when the imagery provider rate-limits
CHIP_DEADLINE_RESERVE_S = 75  # no chip waits beyond timeout_s - this: the model still gets to call finish
CHIP_MIN_M, CHIP_MAX_M = 200, 2000  # imagery_chip's limits
# Search merges best cells closer than merge_m into one site. 120 m (3 cells at 40 m) is the search service's default;
# for large objects a third of their typical size, so the fragments of one airport become one site.
MERGE_MIN_M, MERGE_MAX_M = 120.0, 1000.0
# Seeds are no longer excluded from the search (20 Oct): a result this close to a seed (or inside its outline) is
# that seed, and since every seed was checked with imagery it is confirmed without a second check.
SEED_MATCH_M = 200.0
_RATE_LIMITED = re.compile(r"rate limit|\b429\b|\b403\b", re.I)


# ---- tool inputs (validated before running; a validation error goes back to the model) ----------------------------


class PlanIn(BaseModel):
    concept: str = Field(min_length=1, max_length=80)
    concept_label: str = Field(min_length=1, max_length=80)
    regions: list[str] = Field(min_length=1, max_length=49)
    k: int | None = Field(None, ge=1, le=200)
    approach: str = ""
    typical_size_m: int | None = Field(None, ge=10, le=20000)  # largest extent of one such object on the ground


class OsmIn(BaseModel):
    tags: list[str] = Field(min_length=1, max_length=10)
    region: str | None = None
    bbox: list[float] | None = Field(None, min_length=4, max_length=4)
    limit: int = Field(30, ge=1, le=50)


class GeocodeIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)


class WikidataIn(BaseModel):
    search: str | None = None
    sparql: str | None = Field(None, max_length=4000)
    limit: int = Field(10, ge=1, le=50)


class NewPlace(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    source: str | None = None


class InspectIn(BaseModel):
    places: list[str | NewPlace] = Field(min_length=1, max_length=100)
    question: str = Field(min_length=3, max_length=500)
    size_m: int | None = Field(None, ge=200, le=2000)


class ViewIn(BaseModel):
    place: str | NewPlace
    size_m: int | None = Field(None, ge=200, le=2000)


class SeedIn(BaseModel):
    seed_ids: list[str] = Field(min_length=1, max_length=60)


class SearchIn(BaseModel):
    regions: list[str] | None = None
    k_sites: int | None = Field(None, ge=1, le=100)


class FinishSite(BaseModel):
    site_id: str
    note: str | None = None


class FinishIn(BaseModel):
    sites: list[FinishSite] = []
    summary: str = Field(min_length=1, max_length=4000)


# ---- state -----------------------------------------------------------------------------------------------------------


@dataclass
class Place:
    id: str
    name: str
    lon: float
    lat: float
    source: str
    geometry: dict | None = None  # GeoJSON Polygon/MultiPolygon (OSM areas)
    area_m2: float | None = None
    tags: dict = field(default_factory=dict)
    verdict: dict | None = None
    chip_id: str | None = None


@dataclass
class Site:
    id: str
    lon: float
    lat: float
    similarity: float
    region: str
    cell_count: int
    area_m2: float
    bbox: list[float] | None
    search_rank: int
    search_site_id: str | None = None
    verdict: dict | None = None
    chip_id: str | None = None
    note: str | None = None
    seed_id: str | None = None  # this result is one of the seeds (already checked), so it is confirmed without a check


@dataclass
class Usage:
    tokens: dict[str, dict[str, int]] = field(default_factory=dict)  # per model
    usd: float = 0.0

    def add(self, model: str, usage: Any) -> dict[str, int]:
        t = usage_tokens(usage)
        acc = self.tokens.setdefault(model, dict.fromkeys(t, 0))
        for k, v in t.items():
            acc[k] = acc.get(k, 0) + v
        self.usd += cost_usd(model, t)
        return t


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


SOURCE_NAMES = {"naip": "aerial photo (NAIP)", "sentinel2": "Sentinel-2 satellite image"}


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


def merge_distance(typical_m: float | None) -> float:
    """merge_m for /v1/search: a third of the object's typical size, clamped to 120-1,000 m (120 m when unknown)."""
    if not typical_m:
        return MERGE_MIN_M
    return float(min(max(typical_m / 3, MERGE_MIN_M), MERGE_MAX_M))


def _metres(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    dx = (lon2 - lon1) * 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(dx, (lat2 - lat1) * 110_540)


def _in_ring(lon: float, lat: float, ring: list) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _in_geometry(lon: float, lat: float, geom: dict | None) -> bool:
    """Point in a GeoJSON Polygon/MultiPolygon (outer rings minus holes)."""
    if not geom:
        return False
    polys = [geom.get("coordinates") or []] if geom.get("type") == "Polygon" else geom.get("coordinates") or []
    for rings in polys:
        if rings and _in_ring(lon, lat, rings[0]) and not any(_in_ring(lon, lat, h) for h in rings[1:]):
            return True
    return False


def is_seed_site(site: Site, seed: Place) -> bool:
    """A result site is one of the seeds when its point lies inside the seed's outline, the seed's point inside the
    site's bbox, or the two points are within SEED_MATCH_M of each other."""
    if _in_geometry(site.lon, site.lat, seed.geometry):
        return True
    if site.bbox and site.bbox[0] <= seed.lon <= site.bbox[2] and site.bbox[1] <= seed.lat <= site.bbox[3]:
        return True
    return _metres(site.lon, site.lat, seed.lon, seed.lat) <= SEED_MATCH_M


def _region_label(regions: list[str]) -> str:
    names = [STATE_NAMES.get(r, r) for r in regions]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def _parse_verdict(text: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        d = {}
    verdict = d.get("verdict") if d.get("verdict") in ("yes", "no", "unsure") else "unsure"
    try:
        conf = min(max(float(d.get("confidence", 0.5)), 0.0), 1.0)
    except TypeError, ValueError:
        conf = 0.5
    reason = str(d.get("reason") or "no clear answer from the image check")[:300]
    return {"verdict": verdict, "confidence": round(conf, 2), "reason": reason}


CHECK_STATUS = {"yes": "confirmed", "no": "rejected", "unsure": "uncertain"}


class Harness:
    def __init__(
        self,
        job_id: str,
        meta: dict[str, Any],
        *,
        llm: LLM,
        tools: Tools,
        search: Search,
        redis: Redis,
        settings: AgentSettings,
    ) -> None:
        self.job_id, self.meta = job_id, meta
        self.llm, self.tools, self.search, self.r, self.s = llm, tools, search, redis, settings
        self.t0 = time.monotonic()
        self.options: dict[str, Any] = meta.get("options") or {}
        self.plan: dict[str, Any] | None = None
        self.places: dict[str, Place] = {}
        self.sites: dict[str, Site] = {}
        self.searches: list[dict[str, Any]] = []
        self.last_search: list[Site] = []
        self.query_vector: list[float] | None = None
        self.vector_stats: dict[str, Any] | None = None
        self.seed_ids: list[str] = []
        self.verdicts: list[dict[str, Any]] = []
        self.result_ids: list[str] = []
        self.final_features: list[dict] | None = None
        self.usage = Usage()
        self.steps = 0
        self.images = 0
        self.budget_hit: str | None = None
        self.wrap_up_sent = False
        self.finished = False
        self.status = "running"
        self.error: dict[str, Any] | None = None
        self.step_log: list[dict[str, Any]] = []
        self.tool_ms: dict[str, int] = {}
        self.first_results_ms: int | None = None
        self.served_models: set[str] = set()
        self.build_id: str | None = None
        self.vision_model = settings.vision_model
        self._chip_cooldown_until = 0.0
        self.chip_retries = 0
        self.chips_skipped = 0
        self.container_id: str | None = None  # server-side code execution (web tools' dynamic filtering), reused
        self._counter = 0
        self._traced_msgs = 0  # messages already written to the trace
        self.trace_uri: str | None = None
        self.trace = Trace(
            job_id,
            {
                "prompt_version": prompt_version(),
                "models": {
                    "agent": settings.agent_model,
                    "vision": settings.vision_model,
                    "effort": settings.agent_effort,
                },
                "budgets": {
                    "steps": settings.max_steps,
                    "images": settings.max_images,
                    "usd": settings.max_usd,
                    "timeout_s": settings.timeout_s,
                    "result_cap": settings.result_cap,
                },
                "code_version": settings.version,
                "worker": settings.worker_name,
                "layer": settings.layer,
                "text": meta.get("text", ""),
                "options": meta.get("options") or {},
                "created_at": meta.get("created_at"),
            },
        )

    # ---- events ----------------------------------------------------------------------------------------------------

    async def emit(self, type: str, data: dict[str, Any]) -> None:
        await store.append_event(self.r, self.job_id, type, data)

    async def status_event(self, phase: str, detail: str | None = None) -> None:
        await self.emit("status", {"phase": phase, "detail": detail})

    def _next(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    # ---- budget ----------------------------------------------------------------------------------------------------

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def wrap_up_reason(self) -> str | None:
        """A limit is close: tell the model to finish now."""
        if self.steps >= self.s.max_steps - 2:
            return "steps"
        if self.elapsed() >= self.s.timeout_s - 60:
            return "time"
        if self.usage.usd >= 0.85 * self.s.max_usd:
            return "cost"
        return None

    def hard_stop_reason(self) -> str | None:
        """A limit is reached: the harness finishes without asking the model again."""
        if self.steps >= self.s.max_steps:
            return "steps"
        if self.elapsed() >= self.s.timeout_s - 10:
            return "time"
        if self.usage.usd >= self.s.max_usd:
            return "cost"
        return None

    # ---- main ------------------------------------------------------------------------------------------------------

    async def run(self) -> dict[str, Any]:
        await store.set_status(self.r, self.job_id, "running")
        log.info("job started", extra={"job_id": self.job_id, "worker": self.s.worker_name})
        await self.status_event("parsing", "Understanding your question")
        try:
            async with asyncio.timeout(self.s.timeout_s + 20):
                await self._loop()
            if not self.finished:
                await self._auto_finish()
        except TimeoutError:
            self.budget_hit = self.budget_hit or "time"
            await self._auto_finish()
        except LLMUnavailable as e:
            log.error("llm unavailable", extra={"job_id": self.job_id, "error": str(e)})
            await self._fail("llm_unavailable", "The AI model is not reachable right now. Please try again later.")
        except Exception as e:
            log.exception("job crashed", extra={"job_id": self.job_id, "error": repr(e)})
            await self._fail("internal", "Something went wrong while answering. Please try again.")
        row = self.query_run_row()
        try:
            row["events"] = await store.get_events(self.r, self.job_id)
        except Exception as e:
            log.error("reading events failed", extra={"job_id": self.job_id, "error": repr(e)})
        await self._save_trace(row)
        if self.s.database_url:
            try:
                from earthgrep.db import insert_agent_trace, insert_query_run

                await insert_query_run(self.s.database_url, row)
                await insert_agent_trace(self.s.database_url, self.agent_trace_row(row))
            except Exception as e:
                log.error("query_runs/agent_traces insert failed", extra={"job_id": self.job_id, "error": repr(e)})
        log.info(
            "job finished",
            extra={"job_id": self.job_id, "status": self.status, "usd": round(self.usage.usd, 4), "steps": self.steps},
        )
        return row

    def _first_user_message(self) -> str:
        text = self.meta.get("text", "")
        extra = []
        if self.options.get("regions"):
            extra.append(f"Search only these regions (fixed by the user): {', '.join(self.options['regions'])}.")
        if self.options.get("k"):
            extra.append(f"Return at most {self.options['k']} sites (fixed by the user).")
        suffix = ("\n\n" + " ".join(extra)) if extra else ""
        return f"<user_query>\n{text}\n</user_query>{suffix}"

    async def _loop(self) -> None:
        messages: list[dict[str, Any]] = [{"role": "user", "content": self._first_user_message()}]
        tool_defs = prompts.tools(self.s.web_max_uses)
        nudged_end_turn = False
        while not self.finished:
            stop = self.hard_stop_reason()
            if stop:
                self.budget_hit = stop
                return
            reason = self.wrap_up_reason()
            if reason and not self.wrap_up_sent:
                self.wrap_up_sent = True
                self.budget_hit = self.budget_hit or reason
                note = (
                    f"[harness] Budget almost used up ({reason}). Do not start anything new: call finish now with "
                    "the sites you have checked, and say in the summary that the search stopped early."
                )
                self._append_user_text(messages, note)

            t = time.monotonic()
            resp = await self._orchestrate(messages, tool_defs)
            self.steps += 1
            container = getattr(resp, "container", None)
            if container is not None and getattr(container, "id", None):
                self.container_id = container.id
            model = getattr(resp, "model", None) or self.s.agent_model
            self.served_models.add(model)
            tokens = self.usage.add(model, resp.usage)
            self.step_log.append(
                {"step": self.steps, "model": model, "stop": resp.stop_reason, "ms": _ms(t), "tokens": tokens}
            )
            self.trace.add(
                "llm",
                step=self.steps,
                request={
                    "model": self.s.agent_model,
                    "effort": self.s.agent_effort,
                    "max_tokens": MAX_ORCH_TOKENS,
                    "container": self.container_id,
                    "tools": [d["name"] for d in tool_defs],
                    "new_messages": messages[self._traced_msgs :],
                },
                response={
                    "id": getattr(resp, "id", None),
                    "model": model,
                    "stop_reason": resp.stop_reason,
                    "content": resp.content,
                    "usage": resp.usage,
                },
                tokens=tokens,
                ms=_ms(t),
            )
            messages.append({"role": "assistant", "content": resp.content})
            self._traced_msgs = len(messages)

            for b in resp.content:
                if b.type == "text" and b.text.strip():
                    await self.emit("message", {"role": "agent", "text": b.text.strip(), "format": "markdown"})
                elif b.type == "server_tool_use":
                    inp = b.input if isinstance(b.input, dict) else {}
                    what = inp.get("query") or inp.get("url") or ""
                    await self.emit("tool", {"name": b.name, "summary": f"{b.name}: {what}"[:200], "ms": None})

            if resp.stop_reason == "refusal":
                self.budget_hit = self.budget_hit or "refusal"
                return
            if resp.stop_reason == "pause_turn":
                continue  # server tools paused: send the same history back, the API resumes
            calls = [b for b in resp.content if b.type == "tool_use"]
            if not calls:
                if nudged_end_turn or resp.stop_reason not in ("end_turn", "max_tokens"):
                    return  # -> auto-finish
                nudged_end_turn = True
                self._append_user_text(messages, "[harness] Please call finish now (sites + summary).")
                continue

            results = await self._run_calls(calls)
            messages.append({"role": "user", "content": results})

    async def _orchestrate(self, messages: list[dict[str, Any]], tool_defs: list[dict[str, Any]]) -> Any:
        params: dict[str, Any] = {
            "model": self.s.agent_model,
            "max_tokens": MAX_ORCH_TOKENS,
            "system": [{"type": "text", "text": prompts.SYSTEM}],
            "tools": tool_defs,
            "messages": messages,
            "cache_control": {"type": "ephemeral"},
            "output_config": {"effort": self.s.agent_effort},
            "_fallbacks": self.s.agent_fallbacks == "default",
        }
        if self.container_id:
            params["container"] = self.container_id
        try:
            return await self.llm.create(**params)
        except anthropic.BadRequestError as e:
            if "container" not in params or "container" not in str(e).lower():
                raise
            log.warning("container rejected, continuing without", extra={"job_id": self.job_id, "error": str(e)[:300]})
            self.container_id = None
            params.pop("container")
            return await self.llm.create(**params)

    @staticmethod
    def _append_user_text(messages: list[dict[str, Any]], text: str) -> None:
        last = messages[-1]
        if last["role"] == "user" and isinstance(last["content"], list):
            last["content"].append({"type": "text", "text": text})
        else:
            messages.append({"role": "user", "content": text})

    async def _run_calls(self, calls: list[Any]) -> list[dict[str, Any]]:
        """Run independent tool calls concurrently; set_plan runs first (the plan event leads), finish last (it sees
        every other result). Results go back in the order of the calls."""
        by_id: dict[str, dict[str, Any]] = {}
        for c in calls:
            if c.name == "set_plan":
                by_id[c.id] = await self._call_tool(c)
        middle = [c for c in calls if c.name not in ("set_plan", "finish")]
        for c, res in zip(middle, await asyncio.gather(*(self._call_tool(c) for c in middle)), strict=True):
            by_id[c.id] = res
        for c in calls:
            if c.name == "finish":
                by_id[c.id] = await self._call_tool(c)
        return [by_id[c.id] for c in calls]

    async def _call_tool(self, call: Any) -> dict[str, Any]:
        handler = getattr(self, f"tool_{call.name}", None)
        t = time.monotonic()
        try:
            if handler is None:
                raise ToolError(f"unknown tool {call.name}")
            content, summary = await handler(call.input if isinstance(call.input, dict) else {})
            is_error = False
        except ValidationError as e:
            content, summary, is_error = f"invalid input: {e.errors(include_url=False)}", "invalid input", True
        except ToolError as e:
            content, summary, is_error = str(e), str(e), True
        except SearchError as e:
            msg = "the search service is not available right now" if e.status in (None, 502, 503) else str(e)
            content, summary, is_error = msg, msg, True
        except LLMUnavailable:
            raise
        except Exception as e:
            log.exception("tool failed", extra={"job_id": self.job_id, "tool": call.name})
            content, summary, is_error = f"{call.name} failed: {type(e).__name__}", f"failed ({type(e).__name__})", True
        ms = _ms(t)
        self.tool_ms[call.name] = self.tool_ms.get(call.name, 0) + ms
        if call.name != "finish":
            await self.emit("tool", {"name": call.name, "summary": summary[:300], "ms": ms, "ok": not is_error})
        if not isinstance(content, str | list):
            content = json.dumps(content, separators=(",", ":"), default=str)
        self.trace.add(
            "tool",
            name=call.name,
            id=call.id,
            input=call.input,
            result=content,
            is_error=is_error,
            summary=summary,
            ms=ms,
        )
        return {"type": "tool_result", "tool_use_id": call.id, "content": content, "is_error": is_error}

    # ---- tools: plan and seeds -------------------------------------------------------------------------------------

    def _check_regions(self, regions: list[str]) -> list[str]:
        regions = [r.strip().upper() for r in regions]
        bad = [r for r in regions if r not in us_region_ids()]
        if bad:
            raise ToolError(
                f"unknown regions {bad}: use state ids of the contiguous US like 'US-MA', or 'US' for all of it "
                "(Alaska, Hawaii and other countries are not searchable)"
            )
        return ["US"] if "US" in regions else regions

    async def tool_set_plan(self, inp: dict) -> tuple[Any, str]:
        p = PlanIn.model_validate(inp)
        regions = self._check_regions(self.options.get("regions") or p.regions)
        k = min(self.options.get("k") or p.k or 100, self.s.result_cap)
        self.plan = {
            "concept": p.concept,
            "concept_label": p.concept_label,
            "regions": regions,
            "k": k,
            "layer": self.s.layer,
            "approach": p.approach,
            "typical_size_m": p.typical_size_m,
        }
        await self.emit("plan", self.plan)
        await self.status_event("parsing", f"Finding examples: {p.concept_label}")
        return {"ok": True, "regions": regions, "k": k}, f"Plan: {p.concept_label} in {_region_label(regions)}"

    def _add_place(self, p: Place) -> Place:
        self.places.setdefault(p.id, p)
        return self.places[p.id]

    async def tool_find_osm_places(self, inp: dict) -> tuple[Any, str]:
        q = OsmIn.model_validate(inp)
        region = self._check_regions([q.region])[0] if q.region else None
        if region == "US":
            region = None
        try:
            async with asyncio.timeout(OSM_TIMEOUT_S):
                res = await self.tools.osm_find(q.tags, region, q.bbox, q.limit)
        except TimeoutError:
            raise ToolError(
                f"OpenStreetMap did not answer within {OSM_TIMEOUT_S} s: use more specific tags (e.g. key=value "
                "pairs that only this kind of place has) or a smaller bbox"
            ) from None
        out = []
        for row in res["places"][: q.limit]:
            geom = row.get("geometry")
            is_area = row.get("kind", "polygon") == "polygon" and isinstance(geom, dict)
            if is_area and geom.get("type") not in ("Polygon", "MultiPolygon"):
                is_area = False
            pid = f"osm:{row.get('osm_id')}"
            pl = self._add_place(
                Place(
                    id=pid,
                    name=row.get("name") or "(unnamed)",
                    lon=float(row["lon"]),
                    lat=float(row["lat"]),
                    source="osm",
                    geometry=geom if is_area else None,
                    area_m2=row.get("area_m2"),
                    tags=row.get("tags") or {},
                )
            )
            out.append(
                {
                    "id": pl.id,
                    "name": pl.name,
                    "lon": round(pl.lon, 5),
                    "lat": round(pl.lat, 5),
                    "polygon": pl.geometry is not None,
                    "area_ha": round(pl.area_m2 / 1e4, 1) if pl.area_m2 else None,
                }
            )
        where = _region_label([region]) if region else ("the bbox" if q.bbox else "the US")
        n_poly = sum(1 for o in out if o["polygon"])
        summary = res.get("summary") or f"Found {len(out)} places in OSM ({', '.join(q.tags)}) in {where}"
        meta = {k: res[k] for k in ("total", "sampled", "complete", "notes") if k in res}
        return {"places": out, **meta}, f"{summary} ({n_poly} usable outlines)"

    async def tool_geocode(self, inp: dict) -> tuple[Any, str]:
        q = GeocodeIn.model_validate(inp)
        g = await self.tools.geocode(q.text)
        if not g:
            return {"result": None}, f"No match for '{q.text}'"
        pl = self._add_place(
            Place(id=self._next("geo:"), name=g.get("name") or q.text, lon=g["lon"], lat=g["lat"], source="geocode")
        )
        return {"id": pl.id, **g}, f"Geocoded '{q.text}'"

    async def tool_wikidata(self, inp: dict) -> tuple[Any, str]:
        q = WikidataIn.model_validate(inp)
        if bool(q.search) == bool(q.sparql):
            raise ToolError("give exactly one of search or sparql")
        rows = (
            await self.tools.wikidata_search(q.search, q.limit)
            if q.search
            else await self.tools.wikidata_sparql(q.sparql or "")
        )
        out = []
        for row in rows[:50]:
            lon, lat = row.get("lon"), row.get("lat")
            item: dict[str, Any] = {k: (str(v)[:200] if isinstance(v, str) else v) for k, v in row.items()}
            if lon is not None and lat is not None:
                qid = row.get("qid") or row.get("id") or self._next("row")
                pl = self._add_place(
                    Place(
                        id=f"wd:{qid}",
                        name=str(row.get("label") or row.get("name") or qid),
                        lon=float(lon),
                        lat=float(lat),
                        source="wikidata",
                    )
                )
                item["id"] = pl.id
            out.append(item)
        n_coord = sum("id" in o for o in out)
        return {"rows": out}, f"Wikidata: {len(out)} rows, {n_coord} with coordinates"

    def _resolve(self, ref: str | NewPlace) -> Place | Site:
        if isinstance(ref, NewPlace):
            return self._add_place(
                Place(id=self._next("web:"), name=ref.name, lon=ref.lon, lat=ref.lat, source=ref.source or "web")
            )
        if ref in self.sites:
            return self.sites[ref]
        if ref in self.places:
            return self.places[ref]
        raise ToolError(f"unknown id {ref!r}; use ids from earlier tool results or give {{name, lon, lat}}")

    def _typical_m(self) -> float | None:
        return (self.plan or {}).get("typical_size_m")

    async def _chip(self, target: Place | Site, size_m: int | None) -> tuple[str, bytes, str]:
        """One chip and a line about it for the vision model (width, source, resolution, date). The imagery provider
        (Planetary Computer) answers bursts with 403/429 "rate limit": then every chip fetch of this job waits (shared
        cooldown, exponential backoff with jitter) and tries again, up to CHIP_RETRIES times."""
        size = size_m or chip_size(target, self._typical_m())
        lon, lat = chip_center(target, size)
        deadline = self.t0 + self.s.timeout_s - CHIP_DEADLINE_RESERVE_S  # leave the model time to finish
        for attempt in range(CHIP_RETRIES + 1):
            wait = self._chip_cooldown_until - time.monotonic()
            if time.monotonic() + max(wait, 0) > deadline:
                self.chips_skipped += 1
                raise ChipUnavailable("not checked: the imagery provider is rate-limiting us and time ran short")
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                c = await self.tools.imagery_chip(lon, lat, size, self.s.chip_px)
                break
            except ToolError as e:
                if attempt == CHIP_RETRIES or not _RATE_LIMITED.search(str(e)):
                    raise
                backoff = min(2.0 * 2**attempt, 20.0) * (1 + random.random() * 0.5)
                self._chip_cooldown_until = max(self._chip_cooldown_until, time.monotonic() + backoff)
                self.chip_retries += 1
        chip_id, png = str(c["chip_id"]), c["png_bytes"]
        if not getattr(self.tools, "stores_chips", False):
            await store.store_chip(self.r, chip_id, png)
        return chip_id, png, image_note(c, size)

    async def _vision(
        self, png: bytes, question: str, target: Place | Site, chip_id: str | None = None, note: str = ""
    ) -> dict[str, Any]:
        name = target.name if isinstance(target, Place) else f"search result {target.id}"
        params: dict[str, Any] = dict(
            max_tokens=200,
            system=prompts.VISION_SYSTEM,
            thinking={"type": "disabled"},  # a short JSON verdict; both Haikus accept disabled thinking
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": image_type(png),
                                "data": base64.b64encode(png).decode(),
                            },
                        },
                        {
                            "type": "text",
                            "text": f"Place: {name} at ({target.lon:.5f}, {target.lat:.5f}).\n"
                            + (f"{note}\n" if note else "")
                            + f"Question: {question}",
                        },
                    ],
                }
            ],
        )
        t = time.monotonic()
        try:
            resp = await self.llm.create(model=self.vision_model, **params)
        except anthropic.NotFoundError:
            if self.vision_model == self.s.vision_fallback_model:
                raise
            log.warning("vision model not found, falling back", extra={"model": self.vision_model})
            self.vision_model = self.s.vision_fallback_model
            resp = await self.llm.create(model=self.vision_model, **params)
        model = getattr(resp, "model", None) or self.vision_model
        self.served_models.add(model)
        self.usage.add(model, resp.usage)
        text = "".join(b.text for b in resp.content if b.type == "text")
        verdict = _parse_verdict(text)
        self.trace.add(
            "vision",
            model=model,
            target=target.id,
            chip_id=chip_id,
            question=question,
            response=text,
            verdict=verdict,
            usage=resp.usage,
            ms=_ms(t),
        )
        return verdict

    def _images_allowed(self, wanted: int) -> int:
        by_images = self.s.max_images - self.images
        per_image = cost_usd(self.vision_model, VISION_TOKENS_PER_IMAGE)
        by_usd = int(max(self.s.max_usd * 0.95 - self.usage.usd, 0) / per_image)
        return max(0, min(wanted, by_images, by_usd))

    async def tool_inspect_places(self, inp: dict) -> tuple[Any, str]:
        q = InspectIn.model_validate(inp)
        targets = list({t.id: t for t in (self._resolve(ref) for ref in q.places)}.values())
        # Results that are seeds were confirmed when the search ran: no image, no budget.
        known = [t for t in targets if isinstance(t, Site) and t.seed_id and t.verdict]
        targets = [t for t in targets if not (isinstance(t, Site) and t.seed_id and t.verdict)]
        allowed = self._images_allowed(len(targets))
        skipped = targets[allowed:]
        targets = targets[:allowed]
        self.images += len(targets)
        sites = [t for t in targets if isinstance(t, Site)]
        if sites:
            await self.status_event("verifying", f"Checking {len(sites)} results with aerial imagery")
        chip_sem = asyncio.Semaphore(self.s.vision_concurrency)
        llm_sem = asyncio.Semaphore(self.s.vision_llm_concurrency)

        async def one(t: Place | Site) -> dict[str, Any]:
            try:
                async with chip_sem:  # released before the vision call, so the next chip starts at once
                    chip_id, png, note = await self._chip(t, q.size_m)
            except Exception as e:
                known_err = isinstance(e, ChipUnavailable | ToolError)
                if not known_err:
                    log.warning("chip failed", extra={"job_id": self.job_id, "id": t.id, "error": repr(e)})
                why = str(e)[:200] if known_err else "no aerial image available here"
                v: dict[str, Any] = {"verdict": "unsure", "confidence": 0.0, "reason": why}
                chip_id = None
            else:
                async with llm_sem:
                    v = await self._vision(png, q.question, t, chip_id, note)
            t.verdict, t.chip_id = v, chip_id
            self.verdicts.append({"id": t.id, "question": q.question, **v, "chip_id": chip_id})
            if isinstance(t, Site):
                await self.emit(
                    "check",
                    {
                        "site_id": t.id,
                        "status": CHECK_STATUS[v["verdict"]],
                        "confidence": v["confidence"],
                        "reason": v["reason"],
                        "chip_id": chip_id,
                    },
                )
            return {"id": t.id, **v}

        results = await asyncio.gather(*(one(t) for t in targets))
        counts = {k: sum(r["verdict"] == k for r in results) for k in ("yes", "no", "unsure")}
        out: dict[str, Any] = {"verdicts": results}
        if known:
            out["seed_results"] = [{"id": t.id, "seed": t.seed_id, "verdict": "yes"} for t in known]
            out["seed_note"] = "these results are your seeds, confirmed earlier: not checked again"
        if skipped:
            out["not_checked"] = [t.id for t in skipped]
            out["note"] = "image or cost budget reached: these were not checked"
            self.budget_hit = self.budget_hit or "images"
        what = "results" if sites or known else "candidates"
        summary = f"Checked {len(results)} {what}: {counts['yes']} yes, {counts['no']} no, {counts['unsure']} unsure"
        if known:
            summary += f" (+{len(known)} seeds, confirmed earlier)"
        if skipped:
            summary += f" ({len(skipped)} skipped: budget)"
        return out, summary

    async def tool_view_place(self, inp: dict) -> tuple[Any, str]:
        q = ViewIn.model_validate(inp)
        t = self._resolve(q.place)
        if self._images_allowed(1) < 1:
            raise ToolError("image budget reached")
        self.images += 1
        chip_id, png, note = await self._chip(t, q.size_m)
        t.chip_id = t.chip_id or chip_id
        content = [
            {"type": "text", "text": f"{t.id} at ({t.lon:.5f}, {t.lat:.5f}), north up. {note}".strip()},
            {
                "type": "image",
                "source": {"type": "base64", "media_type": image_type(png), "data": base64.b64encode(png).decode()},
            },
        ]
        return content, f"Looked at {t.id}"

    async def tool_seed_vector(self, inp: dict) -> tuple[Any, str]:
        q = SeedIn.model_validate(inp)
        seeds, unseen, rejected = [], [], []
        for sid in dict.fromkeys(q.seed_ids):
            t = self._resolve(sid)
            if isinstance(t, Site):
                raise ToolError(f"{sid} is a search result, not a seed")
            if t.verdict is None:
                unseen.append(sid)
            elif t.verdict["verdict"] == "no":
                rejected.append(sid)
            else:
                seeds.append(t)
        if unseen:  # pipeline step 3: look at every seed before it shapes the query vector
            raise ToolError(
                f"look at these candidates with inspect_places first, then call seed_vector again: {unseen}"
            )
        if not seeds:
            raise ToolError(f"every seed was rejected by the image check: {rejected}; find other candidates")
        polygons = [{"id": p.id, "geometry": p.geometry} for p in seeds if p.geometry][:50]
        poly_ids = {p["id"] for p in polygons}
        points = [{"id": p.id, "lon": p.lon, "lat": p.lat} for p in seeds if p.id not in poly_ids][:500]
        resp = await self.search.vectors(points, polygons, 25)
        items = {it["id"]: it for it in resp.get("items", [])}
        valid = [
            (p, np.asarray(items[p.id]["vector"], dtype=np.float64)) for p in seeds if items.get(p.id, {}).get("valid")
        ]
        invalid = [p.id for p in seeds if not items.get(p.id, {}).get("valid")]
        await self._emit_seeds({p.id for p, _ in valid}, invalid)
        if len(valid) < 1:
            self.query_vector = None
            raise ToolError(f"no seed has a valid embedding (invalid: {invalid}); outside CONUS or masked?")
        m = np.stack([v / (np.linalg.norm(v) or 1) for _, v in valid])
        mean = m.mean(axis=0)
        mean /= np.linalg.norm(mean) or 1
        to_mean = m @ mean
        pair = (m @ m.T)[np.triu_indices(len(m), 1)] if len(m) > 1 else np.array([1.0])
        self.query_vector = [float(x) for x in mean]
        self.seed_ids = [p.id for p, _ in valid]
        self.vector_stats = {
            "n_requested": len(seeds) + len(rejected),
            "dropped_rejected_by_image": rejected,
            "n_valid": len(valid),
            "invalid": invalid,
            "mean_pairwise_cos": round(float(pair.mean()), 3),
            "min_cos_to_mean": round(float(to_mean.min()), 3),
            "per_seed": [
                {"id": p.id, "cos_to_mean": round(float(c), 3), "cells": items[p.id].get("n_cells")}
                for (p, _), c in zip(valid, to_mean, strict=True)
            ],
        }
        await self.status_event("searching", f"Query vector from {len(valid)} examples")
        return self.vector_stats, f"Built the query vector from {len(valid)} seeds ({len(invalid)} without data)"

    async def _emit_seeds(self, kept: set[str], invalid: list[str]) -> None:
        seeds = []
        for p in self.places.values():
            if p.verdict is None and p.id not in kept and p.id not in invalid:
                continue  # never looked at, never used: not a seed candidate
            if p.id in kept:
                reason = p.verdict["reason"] if p.verdict else "used as an example"
            elif p.id in invalid:
                reason = "no satellite embedding at this location"
            else:
                reason = p.verdict["reason"] if p.verdict else "not used"
            seeds.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "lon": round(p.lon, 6),
                    "lat": round(p.lat, 6),
                    "source": p.source,
                    "kept": p.id in kept,
                    "reason": reason,
                    "chip_id": p.chip_id,
                }
            )
        await self.emit("seeds", {"seeds": seeds})

    # ---- tools: search and finish ----------------------------------------------------------------------------------

    async def tool_similarity_search(self, inp: dict) -> tuple[Any, str]:
        q = SearchIn.model_validate(inp)
        if self.query_vector is None:
            raise ToolError("no query vector yet: call seed_vector first")
        plan = self.plan or {}
        regions = self._check_regions(self.options.get("regions") or q.regions or plan.get("regions") or ["US"])
        k = min(q.k_sites or plan.get("k") or 100, self.s.result_cap, 100)
        if self.build_id is None:
            self.build_id = (await self.search.health()).get("build_id")
        await self.status_event("searching", f"Searching {_region_label(regions)}")
        seeds = [self.places[i] for i in self.seed_ids]
        merge_m = merge_distance(self._typical_m())
        t = time.monotonic()
        # No exclude list (20 Oct): seeds may be among the results, and are confirmed below without a new check.
        resp = await self.search.search(self.query_vector, regions, k, [], merge_m=merge_m)
        n = len(self.searches) + 1
        stats = resp.get("stats", {}) | {"ms_roundtrip": _ms(t), "regions": regions, "k_sites": k, "merge_m": merge_m}
        self.searches.append(stats)
        found = []
        for i, s in enumerate(resp.get("sites", [])[:k], start=1):
            site = Site(
                id=f"s{n}_{i:03d}",
                lon=float(s["lon"]),
                lat=float(s["lat"]),
                similarity=float(s["similarity"]),
                region=s.get("region") or (regions[0] if len(regions) == 1 else "US"),
                cell_count=int(s.get("cell_count") or 1),
                area_m2=float(s.get("area_m2") or 1600 * int(s.get("cell_count") or 1)),
                bbox=s.get("bbox"),
                search_rank=i,
                search_site_id=s.get("site_id"),
            )
            seed = next((p for p in seeds if is_seed_site(site, p)), None)
            if seed is not None and seed.verdict:
                site.seed_id, site.chip_id = seed.id, seed.chip_id
                site.verdict = {
                    "verdict": "yes",
                    "confidence": seed.verdict.get("confidence", 1.0),
                    "reason": f"one of the example places ({seed.name}), checked with imagery before the search",
                }
            self.sites[site.id] = site
            found.append(site)
        self.last_search = found
        # Show the list (unverified except seeds) at once; the final results event replaces it.
        await self._emit_results(found, preliminary=True)
        for site in found:
            if site.seed_id and site.verdict:
                await self.emit(
                    "check",
                    {
                        "site_id": site.id,
                        "status": "confirmed",
                        "confidence": site.verdict["confidence"],
                        "reason": site.verdict["reason"],
                        "chip_id": site.chip_id,
                    },
                )
        if self.first_results_ms is None:
            self.first_results_ms = _ms(self.t0)
        out = {
            "sites": [
                {
                    "id": s.id,
                    "lon": round(s.lon, 5),
                    "lat": round(s.lat, 5),
                    "sim": round(s.similarity, 3),
                    "ha": round(s.area_m2 / 1e4, 1),
                    "region": s.region,
                }
                | ({"seed": s.seed_id} if s.seed_id else {})
                for s in found
            ],
            "stats": {k2: stats.get(k2) for k2 in ("mode", "cells_scanned", "clusters_probed", "ms")},
        }
        n_seed = sum(1 for s in found if s.seed_id)
        if n_seed:
            out["seed_note"] = f"{n_seed} results are your seeds (field 'seed'): already confirmed, no check needed"
        best = f", best similarity {found[0].similarity:.2f}" if found else ""
        seeds_txt = f", {n_seed} of them seeds" if n_seed else ""
        return out, f"Found {len(found)} sites in {_region_label(regions)}{best}{seeds_txt}"

    def _feature(self, s: Site, rank: int) -> dict[str, Any]:
        v = s.verdict
        verification = (
            {"status": CHECK_STATUS[v["verdict"]], "confidence": v["confidence"], "reason": v["reason"]}
            if v
            else {"status": "unverified", "confidence": None, "reason": None}
        )
        outline = None
        if s.bbox and len(s.bbox) == 4 and s.bbox[0] < s.bbox[2] and s.bbox[1] < s.bbox[3]:
            w, so, e, n = s.bbox
            outline = {"type": "Polygon", "coordinates": [[[w, so], [e, so], [e, n], [w, n], [w, so]]]}
        details: dict[str, Any] = {
            "search_rank": s.search_rank,
            "search_site_id": s.search_site_id,
            "outline_is_bbox": outline is not None,
        }
        if s.chip_id:
            details["chip_id"] = s.chip_id
        if s.note:
            details["agent_note"] = s.note
        return {
            "type": "Feature",
            "id": s.id,
            "geometry": {"type": "Point", "coordinates": [round(s.lon, 6), round(s.lat, 6)]},
            "properties": {
                "site_id": s.id,
                "rank": rank,
                "similarity": round(max(min(s.similarity, 1.0), -1.0), 4),
                "region": s.region,
                "cell_count": max(s.cell_count, 1),
                "area_m2": s.area_m2,
                "outline": outline,
                "verification": verification,
                "links": {"google_maps": f"https://www.google.com/maps/@{s.lat:.6f},{s.lon:.6f},16z"},
                "details": details,
            },
        }

    async def _emit_results(self, sites: list[Site], preliminary: bool) -> list[dict]:
        features = [self._feature(s, i) for i, s in enumerate(sites, start=1)]
        bbox = None
        if sites:
            lons, lats = [s.lon for s in sites], [s.lat for s in sites]
            bbox = [min(lons) - 0.01, min(lats) - 0.01, max(lons) + 0.01, max(lats) + 0.01]
        last = self.searches[-1] if self.searches else {}
        result_id = self._next("r")
        await self.emit(
            "results",
            {
                "result_id": result_id,
                "replaces": self.result_ids[-1] if self.result_ids else None,
                "sites": {"type": "FeatureCollection", "features": features},
                "bbox": bbox,
                "truncated": False,
                "preliminary": preliminary,
                "stats": {
                    "layer": self.s.layer,
                    "build_id": self.build_id,
                    "mode": last.get("mode"),
                    "regions": last.get("regions", []),
                    "cells_scanned": last.get("cells_scanned"),
                    "bytes_read": last.get("bytes_read"),
                    "ms_total": _ms(self.t0),
                    "ms_search": last.get("ms"),
                },
            },
        )
        self.result_ids.append(result_id)
        return features

    async def tool_finish(self, inp: dict) -> tuple[Any, str]:
        q = FinishIn.model_validate(inp)
        chosen: list[Site] = []
        unknown = []
        for fs in q.sites:
            s = self.sites.get(fs.site_id)
            if s is None:
                unknown.append(fs.site_id)
                continue
            if all(c.id != s.id for c in chosen):
                s.note = fs.note
                chosen.append(s)
        chosen = self._with_all_confirmed(chosen)
        await self._finalize(chosen[: self.s.result_cap], q.summary)
        note = f" (ignored unknown ids {unknown})" if unknown else ""
        return {"ok": True}, f"Finished with {len(chosen)} sites{note}"

    def _with_all_confirmed(self, chosen: list[Site]) -> list[Site]:
        """Every confirmed site of the last search is shown, even when the model listed fewer: confirmed ones first
        (the model's order, then the missing ones by rank), then the model's other picks."""
        ids = {s.id for s in chosen}

        def ok(s: Site) -> bool:
            return bool(s.verdict and s.verdict["verdict"] == "yes")

        missing = [s for s in self.last_search if ok(s) and s.id not in ids]
        return [s for s in chosen if ok(s)] + missing + [s for s in chosen if not ok(s)]

    async def _finalize(self, sites: list[Site], summary: str) -> None:
        if self.finished:
            return
        self.finished = True
        if sites or self.result_ids:
            self.final_features = await self._emit_results(sites, preliminary=False)
        else:
            self.final_features = []
        await self.emit("message", {"role": "agent", "text": summary, "format": "markdown"})
        await self.status_event("done", None)
        await store.set_status(self.r, self.job_id, "done")
        self.status = "done"

    async def _auto_finish(self) -> None:
        """The model did not call finish (budget, refusal, gave up): return what exists, and say so."""
        if self.finished:
            return
        reason = self.budget_hit or "stopped"
        found = self.last_search
        keep = [s for s in found if not (s.verdict and s.verdict["verdict"] == "no")]
        order = {"yes": 0, "unsure": 1}
        keep.sort(key=lambda s: (order.get(s.verdict["verdict"], 2) if s.verdict else 2, -s.similarity))
        why = {
            "steps": "it used its step budget",
            "time": "it ran out of time",
            "cost": "it reached its cost budget",
            "images": "it reached its image budget",
            "refusal": "the model declined to continue",
        }.get(reason, "it stopped before finishing")
        if keep:
            n_checked = sum(1 for s in keep if s.verdict)
            text = (
                f"The agent stopped early because {why}. Here are the {len(keep)} most similar sites it found "
                f"({n_checked} checked with imagery, rejected ones removed); the rest are unverified."
            )
        else:
            text = f"The agent stopped early because {why}, before it had results to show. Please try again."
        await self._finalize(keep[: self.s.result_cap], text)

    async def _fail(self, code: str, message: str) -> None:
        self.status = "failed"
        self.error = {"code": code, "message": message, "retry_after_s": None, "details": {}}
        with contextlib.suppress(Exception):
            await self.emit("error", self.error)
            await self.status_event("failed", None)
            await store.set_status(self.r, self.job_id, "failed")

    # ---- log row and trace -----------------------------------------------------------------------------------------

    async def _save_trace(self, row: dict[str, Any]) -> None:
        """Footer line + upload. A failed upload is logged and never fails the job."""
        self.trace.add(
            "footer",
            status=row["status"],
            error=row["error"],
            cost_usd=row["cost_usd"],
            tokens=row["tokens"],
            budget=row["budget"],
            total_ms=row["timings"]["total_ms"],
            served_models=row["models"]["served"],
        )
        try:
            self.trace_uri = await self.trace.save(self.s.store, self.s.trace_dir)
        except Exception as e:
            log.error("trace upload failed", extra={"job_id": self.job_id, "error": repr(e)[:300]})

    def agent_trace_row(self, row: dict[str, Any]) -> dict[str, Any]:
        tok_in = sum(
            t.get("input", 0) + t.get("cache_read", 0) + t.get("cache_write", 0) for t in self.usage.tokens.values()
        )
        tok_out = sum(t.get("output", 0) for t in self.usage.tokens.values())
        return {
            "job_id": self.job_id,
            "trace_uri": self.trace_uri,
            "prompt_version": prompt_version(),
            "models": row["models"],
            "steps": self.steps,
            "tokens_in": tok_in,
            "tokens_out": tok_out,
            "usd": row["cost_usd"],
        }

    def query_run_row(self) -> dict[str, Any]:
        seeds = [
            {
                "id": p.id,
                "name": p.name,
                "lon": p.lon,
                "lat": p.lat,
                "source": p.source,
                "polygon": p.geometry is not None,
                "kept": p.id in self.seed_ids,
                "verdict": p.verdict,
            }
            for p in self.places.values()
            if p.verdict is not None or p.id in self.seed_ids
        ]
        return {
            "job_id": self.job_id,
            "session_id": self.meta.get("session_id", ""),
            "user_id": self.meta.get("user_id") or None,
            "conversation_id": self.meta.get("conversation_id"),
            "client_msg_id": self.meta.get("client_msg_id"),
            "text": self.meta.get("text", ""),
            "status": self.status,
            "error": self.error,
            "plan": self.plan,
            "seeds": seeds,
            "query_vector_stats": self.vector_stats,
            "search_stats": self.searches,
            "sites": {"type": "FeatureCollection", "features": self.final_features or []},
            "verdicts": self.verdicts,
            "models": {
                "agent": self.s.agent_model,
                "vision": self.vision_model,
                "served": sorted(self.served_models),
                "effort": self.s.agent_effort,
            },
            "tokens": self.usage.tokens,
            "cost_usd": round(self.usage.usd, 5),
            "timings": {
                "worker": self.s.worker_name,
                "total_ms": _ms(self.t0),
                "first_results_ms": self.first_results_ms,
                "tools_ms": self.tool_ms,
                "steps": self.step_log,
            },
            "budget": {
                "limits": {
                    "steps": self.s.max_steps,
                    "images": self.s.max_images,
                    "usd": self.s.max_usd,
                    "timeout_s": self.s.timeout_s,
                    "result_cap": self.s.result_cap,
                },
                "used": {
                    "steps": self.steps,
                    "images": self.images,
                    "usd": round(self.usage.usd, 5),
                    "chip_retries": self.chip_retries,
                    "chips_skipped": self.chips_skipped,
                },
                "hit": self.budget_hit,
            },
            "layer": self.s.layer,
            "build_id": self.build_id,
            "code_version": self.s.version,
            "created_at": self.meta.get("created_at") or store.now_iso(),
        }
