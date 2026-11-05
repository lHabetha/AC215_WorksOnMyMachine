"""Easter eggs: the one place where a user's words are matched on purpose (Linus 5 Nov 2026, an explicit exception
to "never hardcode searches"). Nothing here changes real search behaviour: a message either is an egg, answered
without the agent loop, or goes on to the agent unchanged.

"Find Waldo": a cheap regex pre-check (no model call for any message without the word), then one small Haiku
yes/no call, so that "find Waldo" and "where's Wally?" play the egg while "Waldo Lake, Oregon" or "parking lots in
Waldo, Florida" are searched as usual. Any failure of that call means no egg. The frontend plays it (app2/waldo.ts):
an original hiker hidden on the map, never the book character's art.
"""

import asyncio
import json
import logging
import re
import time
from typing import Any

from earthgrep.agent_schemas import EventType, FinalData, FinalKind, LlmPurpose
from earthgrep_agents.v2.api import ToolContext

log = logging.getLogger(__name__)

WALDO = "waldo"  # FinalData.easter_egg
_HINT = re.compile(r"wal+d[o0]|\bwal+y\b", re.I)
_TIMEOUT_S = 10.0
_SYSTEM = (
    "You sort messages sent to Earthgrep, a search engine for satellite imagery. Answer whether the user is asking "
    "to find Waldo (called Wally in the UK), the hidden character from the picture-book puzzles, seriously or as a "
    "joke. Real places, streets, lakes, businesses or people named Waldo or Wally that the user wants found on a map "
    "are not that: answer false for them."
)
_SCHEMA = {
    "type": "object",
    "properties": {"waldo": {"type": "boolean"}},
    "required": ["waldo"],
    "additionalProperties": False,
}
WALDO_TEXT = (
    "Waldo is too small for me: one Earthgrep pixel is 10 m wide, and a person fits in it many times over.\n\n"
    "But somebody else has wandered onto the map. **Can you spot the little hiker in the green bobble hat?** "
    "Click them when you find them."
)


def might_be_waldo(text: str) -> bool:
    """The regex pre-check: only these messages cost a model call."""
    return bool(_HINT.search(text))


def _answer(resp: Any) -> bool:
    blocks = resp.get("content", []) if isinstance(resp, dict) else getattr(resp, "content", [])
    for b in blocks:
        kind = b.get("type") if isinstance(b, dict) else getattr(b, "type", None)
        if kind != "text":
            continue
        raw = b.get("text", "") if isinstance(b, dict) else b.text
        m = re.search(r"\{.*\}", raw, re.S)
        try:
            return bool(m and json.loads(m.group(0)).get("waldo") is True)
        except json.JSONDecodeError, AttributeError:
            return False
    return False


async def asks_for_waldo(ctx: ToolContext, text: str) -> bool:
    """True when the message asks to find Waldo; False without the word, or when the check fails or times out."""
    if not might_be_waldo(text):
        return False
    params: dict[str, Any] = {
        "model": ctx.settings.vision_model,
        "max_tokens": 50,
        "system": _SYSTEM,
        "thinking": {"type": "disabled"},
        "output_config": {"format": {"type": "json_schema", "schema": _SCHEMA}},
        "messages": [{"role": "user", "content": [{"type": "text", "text": text[:500]}]}],
    }
    try:
        resp = await asyncio.wait_for(ctx.meter.create(ctx.call(LlmPurpose.other), **params), _TIMEOUT_S)
    except Exception:  # an egg never breaks a message: on any failure the agent answers as usual
        log.warning("waldo check failed", exc_info=True, extra={"run_id": ctx.run_id, "job_id": ctx.job_id})
        return False
    return _answer(resp)


async def easter_egg(ctx: ToolContext, text: str) -> FinalData | None:
    """The egg's final event (emitted here), or None: then the message goes to the agent."""
    t0 = time.monotonic()
    if not await asks_for_waldo(ctx, text):
        return None
    final = FinalData(
        kind=FinalKind.reply, text=WALDO_TEXT, easter_egg=WALDO, search_id=ctx.search_id,
        cost_usd=round(await ctx.meter.message_usd(ctx.message_id), 4), elapsed_s=round(time.monotonic() - t0, 1),
    )  # fmt: skip
    await ctx.events.emit(EventType.final, final)
    log.info("v2 easter egg", extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "egg": WALDO})
    return final
