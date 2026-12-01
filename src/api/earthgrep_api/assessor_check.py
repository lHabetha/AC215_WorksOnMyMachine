"""POST /assessor/properties/{id}/ai-check: a live AI look at one property's two photos, on request.

Most properties have no result in the release ("Not checked yet"): nothing has looked at them. This endpoint lets a
signed-in user ask Claude to look now. It sends the property's spring 2023 and spring 2025 pictures (the same JPEGs
the app shows, with the lot line drawn in yellow, at most `max_views` views) and asks, with a JSON schema, for a
verdict, one or two sentences and the changes it sees, following the labelling rules of the evaluation
(experiments/ma-assessor/eval/LABELING.md, short form).

It is a quick single look, not the release's method (first look, close-up check, calibration): the answer is shown as
"AI quick check", is never written into the release and is never counted in any published number. Results are kept in
memory per release and property, so asking again costs nothing.

Spend and load: only the main key (ANTHROPIC_API_KEY); never the fallback key, which backs the live app. At most
`concurrent` calls at a time across the process and `per_user_hour` per user, and each call has a hard timeout. Each
response is booked in llm_calls when a database is there (purpose 'other')."""

import asyncio
import base64
import io
import json
import os
import time
from collections import OrderedDict, deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from earthgrep.runlog import get_logger
from earthgrep_api.assessor_llm import Book

log = get_logger("api.assessor")
Verdict = Literal["change", "none", "unclear"]

KINDS = {
    "new_building": "a new main building on a lot without one, or one that replaced a demolished main building",
    "addition": "the footprint of the main building grew, an attached garage was added, or a part got a second storey",
    "outbuilding": "a new detached garage, barn, shed, cottage, greenhouse or pool house",
    "pool": "a new in-ground or above-ground pool (under a cover too), or a clearly bigger one",
    "deck": "a new or bigger deck, porch, veranda or patio",
    "solar": "new solar panels on a roof or on the ground",
    "paving": "a new or clearly bigger driveway, parking area or court",
    "dock": "a new or clearly longer dock or pier",
    "demolition": "a building that is gone",
    "site_work": "ground cleared for building, a foundation or a pool hole; the building is not there yet",
    "other": "another clear change that matters for the value (tennis court, large wall, hot tub)",
}

SYSTEM = """You compare two aerial photos of one property on Cape Cod, Massachusetts: spring {before} (15 cm per pixel,
left or first) and spring {after} (7.5 cm per pixel, sharper, right or second). Both show the same ground, north up.
The property's lot line is drawn in yellow on both photos. The earlier photo is blurrier: something that is only
easier to see in {after} is not new.

Report lasting physical changes between the two photos that could matter for a property's assessed value. A change
counts when all of this is true:
1. It is a real change of the ground or buildings, not of light, season, shadow, camera angle or roof lean.
2. More than half of it is inside the yellow line (or it clearly belongs to this property and only leans over).
3. It is big enough: addition 40 sq ft, deck/porch/patio 80 sq ft, outbuilding 60 sq ft, paving 300 sq ft, solar
   4 panels, any pool.

Not a change: a pool cover taken on or off, a new roof cover or paint, tents, tarps, boats, cars, containers,
furniture, trampolines, vegetation, snow or water. If something is hidden by trees or deep shadow in one photo and
you cannot tell, do not guess: say so and mark it not sure.

Kinds:
{kinds}

Answer with the JSON fields:
- verdict: "change" if you are sure of at least one change, "none" if you see no change, "unclear" if the photos do
  not let you decide.
- summary: one or two short plain sentences for a reader who sees the photos, e.g. "A new in-ground pool behind the
  house and a larger patio." or "No visible change."
- changes: each change once: kind, what (a few words: what and where on the lot), sure (true if you would expect to be
  right 9 times out of 10), certainty (0 to 100: how likely it is a real, lasting change that counts), view (the number
  of the photo pair where it shows best) and outline.
- outline: 4 to 16 points [x, y] along the edge of the changed part only, traced carefully on the {after} photo of that
  pair (on the {before} photo for something that is gone). Use PIXELS of that photo: x from its left edge, y from its
  top edge; its size in pixels is given before the photos. Leave out shadows; for an addition or a bigger deck trace
  only the new part. The size shown to the reader is computed from it."""


def output_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["verdict", "summary", "changes"],
        "properties": {
            "verdict": {"type": "string", "enum": ["change", "none", "unclear"]},
            "summary": {"type": "string"},
            "changes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["kind", "what", "sure", "certainty", "view", "outline"],
                    "properties": {
                        "kind": {"type": "string", "enum": sorted(KINDS)},
                        "what": {"type": "string"},
                        "sure": {"type": "boolean"},
                        "certainty": {"type": "integer"},
                        "view": {"type": "integer"},
                        "outline": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                    },
                },
            },
        },
    }


@dataclass(frozen=True)
class ViewPair:
    """One picture pair of a property: the view number, both JPEGs, and the lot line in picture fractions."""

    view: int
    before: bytes
    after: bytes
    outline: list[list[list[float]]] = field(default_factory=list)
    ground_ft: tuple[float, float] | None = None  # how wide and high the picture is on the ground


@dataclass(frozen=True)
class CheckChange:
    kind: str
    what: str
    sure: bool
    view: int
    certainty: int | None = None
    shape: list[list[float]] | None = None  # in picture fractions, like a finding's shape
    area_sqft: float | None = None


@dataclass(frozen=True)
class CheckResult:
    verdict: Verdict
    summary: str
    changes: list[CheckChange]
    model: str
    at: str  # ISO time, UTC
    views: int  # how many picture pairs were looked at


class CheckError(Exception):
    """A check that could not run: (HTTP status, error code, message for the user)."""

    def __init__(self, status: int, code: str, message: str, retry_after_s: int | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.retry_after_s = status, code, message, retry_after_s


def draw_outline(jpeg: bytes, outline: Sequence[Sequence[Sequence[float]]], max_px: int = 1024) -> bytes:
    """The JPEG with the lot line drawn in yellow, at most `max_px` on a side (fewer image tokens). A picture PIL
    cannot read goes out as it is."""
    from PIL import Image, ImageDraw, UnidentifiedImageError

    try:
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
    except UnidentifiedImageError, OSError:
        return jpeg
    if max(im.size) > max_px:
        im.thumbnail((max_px, max_px))
    w, h = im.size
    d = ImageDraw.Draw(im)
    width = max(2, round(max(w, h) / 300))
    for ring in outline:
        pts = [(float(x) * w, float(y) * h) for x, y in ring]
        if len(pts) >= 2:
            d.line([*pts, pts[0]], fill=(255, 214, 0), width=width, joint="curve")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def picture_size(jpeg: bytes, max_px: int = 1024) -> tuple[int, int] | None:
    """The size in pixels that Claude gets (see draw_outline)."""
    from PIL import Image, UnidentifiedImageError

    try:
        im = Image.open(io.BytesIO(jpeg))
    except UnidentifiedImageError, OSError:
        return None
    if max(im.size) > max_px:
        im.thumbnail((max_px, max_px))
    return im.size


def to_shape(outline: Any, size: tuple[int, int] | None) -> list[list[float]] | None:
    """An outline in pixels -> picture fractions, or None when it cannot be one (too few points, off the picture)."""
    if size is None or not isinstance(outline, list) or len(outline) < 3:
        return None
    pts = []
    for p in outline[:60]:
        if not isinstance(p, list) or len(p) != 2 or not all(isinstance(v, int | float) for v in p):
            return None
        x, y = p[0] / size[0], p[1] / size[1]
        if not (-0.03 <= x <= 1.03 and -0.03 <= y <= 1.03):
            return None
        pts.append([round(min(max(x, 0.0), 1.0), 5), round(min(max(y, 0.0), 1.0), 5)])
    return pts if _area(pts) > 0 else None


def _area(pts: list[list[float]]) -> float:
    pairs = zip(pts, [*pts[1:], pts[0]], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2


def _change(c: dict[str, Any], pairs: dict[int, ViewPair]) -> CheckChange:
    view = c["view"] if isinstance(c.get("view"), int) else 0
    if pairs and view not in pairs:  # an unknown picture: keep the change, without an outline
        view, shape = next(iter(pairs)), None
    else:
        shape = to_shape(c.get("outline"), picture_size(pairs[view].after)) if pairs else None
    ground = pairs[view].ground_ft if pairs else None
    area = None
    if shape and ground and c["kind"] not in ("demolition", "site_work", "other"):
        area = float(round(_area(shape) * ground[0] * ground[1], -1))
    certainty = c.get("certainty")
    return CheckChange(
        kind=str(c["kind"]),
        what=str(c.get("what") or "").strip()[:300],
        sure=bool(c.get("sure")),
        view=view,
        certainty=min(max(certainty, 0), 100) if isinstance(certainty, int) else None,
        shape=shape,
        area_sqft=area,
    )


def to_result(reply: dict[str, Any], model: str, views: int, pairs: Sequence[ViewPair] = ()) -> CheckResult:
    """Claude's reply -> a result, keeping only what the schema allows. `pairs`: the pictures it looked at."""
    by_view = {p.view: p for p in pairs}
    said = reply.get("verdict")
    verdict: Verdict = "change" if said == "change" else "none" if said == "none" else "unclear"
    changes = [
        _change(c, by_view) for c in reply.get("changes") or [] if isinstance(c, dict) and c.get("kind") in KINDS
    ][:12]
    if verdict == "change" and not any(c.sure for c in changes):
        verdict = "unclear"
    summary = str(reply.get("summary") or "").strip()[:600]
    if not summary:
        summary = "No visible change." if verdict == "none" else "The AI could not decide from the photos."
    return CheckResult(
        verdict=verdict,
        summary=summary,
        changes=changes,
        model=model,
        at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        views=views,
    )


class AiChecker:
    """Live AI checks of single properties. `client` is injectable for tests (an object with `messages.create`)."""

    def __init__(
        self,
        model: str = "claude-opus-5-5",
        timeout_s: float = 90.0,
        client: Any = None,
        book: Book | None = None,
        max_views: int = 8,  # the most a property has: a skipped view could hide a change
        concurrent: int = 2,
        per_user_hour: int = 40,
        cache_size: int = 2048,
    ) -> None:
        self.model, self.timeout_s, self.book = model, timeout_s, book
        self.max_views, self.per_user_hour = max_views, per_user_hour
        if client is None:
            key = os.environ.get("ANTHROPIC_API_KEY")  # never the fallback key: it is the live app's backup
            if key:
                import anthropic

                client = anthropic.AsyncAnthropic(api_key=key, max_retries=1, timeout=timeout_s)
        self.client = client
        self._slots = asyncio.Semaphore(concurrent)
        self._calls: dict[str, deque[float]] = {}
        self._cache: OrderedDict[tuple[str, str], CheckResult] = OrderedDict()
        self.cache_size = cache_size
        self._running: dict[tuple[str, str], asyncio.Task[CheckResult]] = {}

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def cached(self, release: str, parcel_id: str) -> CheckResult | None:
        return self._cache.get((release, parcel_id))

    def _allow(self, user_id: str) -> None:
        now = time.monotonic()
        q = self._calls.setdefault(user_id or "unknown", deque())
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= self.per_user_hour:
            msg = "You have used the AI check many times in the last hour. Try again later."
            raise CheckError(429, "rate_limited", msg, retry_after_s=int(3600 - (now - q[0])) + 1)
        q.append(now)

    def _params(self, pairs: Sequence[ViewPair], before: int, after: int) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for p in pairs:
            text = f"Photo pair {p.view}: spring {before} first, spring {after} second."
            size = picture_size(p.after)
            if size is not None:
                text += f" Each photo is {size[0]} pixels wide and {size[1]} pixels high."
            content.append({"type": "text", "text": text})
            for jpeg in (p.before, p.after):
                data = base64.b64encode(draw_outline(jpeg, p.outline)).decode()
                source = {"type": "base64", "media_type": "image/jpeg", "data": data}
                content.append({"type": "image", "source": source})
        content.append({"type": "text", "text": "Compare the two years of this property and fill the JSON fields."})
        kinds = "\n".join(f"- {k}: {v}" for k, v in KINDS.items())
        return {
            "model": self.model,
            "max_tokens": 16000,  # a cap, not a target: Opus always thinks, and thinking counts toward it
            "system": SYSTEM.format(before=before, after=after, kinds=kinds),
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": output_schema()}},
        }

    async def _run(self, pairs: Sequence[ViewPair], before: int, after: int, user_id: str) -> CheckResult:
        import anthropic

        params = await asyncio.to_thread(self._params, pairs, before, after)
        t0 = time.monotonic()
        async with self._slots:
            try:
                resp = await asyncio.wait_for(self.client.messages.create(**params), self.timeout_s)
            except TimeoutError:
                raise CheckError(504, "ai_timeout", "The AI check took too long. Try again.") from None
            except anthropic.RateLimitError:
                msg = "The AI is busy. Try again in a minute."
                raise CheckError(429, "rate_limited", msg, retry_after_s=60) from None
            except anthropic.APIStatusError as e:
                log.warning("assessor ai-check refused", extra={"status": e.status_code})
                raise CheckError(503, "ai_unavailable", "The AI check is not available right now.") from None
            except anthropic.APIError as e:
                log.warning("assessor ai-check failed", extra={"error": type(e).__name__})
                raise CheckError(503, "ai_unavailable", "The AI check is not available right now.") from None
        ms = int((time.monotonic() - t0) * 1000)
        if self.book is not None:
            try:
                await self.book(resp, user_id, ms)
            except Exception as e:
                log.error("assessor ai-check: ledger write failed", extra={"error": repr(e)})
        text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), "")
        try:
            reply = json.loads(text)
        except ValueError:
            reply = None
        if not isinstance(reply, dict):
            raise CheckError(502, "ai_bad_answer", "The AI gave no usable answer. Try again.")
        return to_result(reply, str(getattr(resp, "model", None) or self.model), len(pairs), pairs)

    async def check(
        self, release: str, parcel_id: str, pairs: Sequence[ViewPair], before: int, after: int, user_id: str
    ) -> CheckResult:
        """The result for this property (cached per release), or CheckError."""
        key = (release, parcel_id)
        hit = self._cache.get(key)
        if hit is not None:
            self._cache.move_to_end(key)
            return hit
        if not self.enabled:
            raise CheckError(503, "ai_unavailable", "The AI check is not set up on this server.")
        if not pairs:
            raise CheckError(404, "not_found", "There are no photos of this property to check.")
        running = self._running.get(key)
        if running is None:  # two clicks on the same property share one call
            self._allow(user_id)
            running = asyncio.ensure_future(self._run(pairs[: self.max_views], before, after, user_id))
            self._running[key] = running
            running.add_done_callback(lambda _t: self._running.pop(key, None))
        result = await asyncio.shield(running)
        self._cache[key] = result
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return result
