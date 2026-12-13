"""Scripted model (P40a): a stand-in for `AsyncAnthropic().beta.messages` that plays fixed scripts, offline, no keys.

The Meter takes `ScriptedAnthropic().beta.messages` as its `messages=`: `.create(**params)` returns an
`anthropic.types.beta.BetaMessage`; `.stream(**params)` is an async context manager that yields the raw stream
events (message_start, content_block_start / delta / stop with thinking, text and input_json deltas, message_delta,
message_stop) and has `get_final_message()`. Responses carry a `msg_scripted_<uuid>` id (unique, so the ledger keyed
on it never collides), the requested model and realistic usage (input from the prompt's size, cache reads after the
first call, output from the reply), so ledger rows have cost.

A script is picked by the newest user text in `messages` (the loop starts a fresh conversation per user message);
the step is the number of assistant turns already in `messages`. Tool inputs follow the tool results the loop sent
back (the search handle from set_scope, the scope line from show, the changed line from a refine search), and a
refused or failed tool result ends the script with a plain reply instead of looping. Scripts (P52 uses them too):

- cp2: "golf courses in Middlesex County, Massachusetts": set_scope -> set_polygon -> find_examples(osm) ->
  search(initial) -> check -> search(refine) -> check -> show -> final with the scope line and what changed;
- cant_answer ("solar farms in Kenya"), other_year ("... in 2019": an older-year search), since_year ("new ... since
  2018": a change search), question ("parks in Georgia": asks back), and a plain reply for anything else;
- in a chat with searches (routing without a click): follow_refine ("refine it": find_feedback twice, refine, check,
  show, on the active search), new_in_chat ("now solar farms in Vermont": a new search), unclear ("what about the
  other ones?": a question back). The script reads the newest <user_message> and "Active search: sN" of the state.
- energy ("solar farms over 50 MW built after 2020"): a change search since the year, then show with an energy
  filter (D49) and a final message with the counts;
- file_request ("write a PDF report ..."): make_file (PDF and CSV) on the active search, then one line on the files;
  in a chat without results the tool refuses and the script ends with a plain reply.
"""

import json
import re
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from anthropic.types.beta import BetaMessage, BetaRawMessageStreamEvent
from pydantic import TypeAdapter

from earthgrep.runlog import get_logger

log = get_logger("scripted")
_EVENT = TypeAdapter(BetaRawMessageStreamEvent)


@dataclass(frozen=True)
class Step:
    """One assistant turn: summarized thinking, then a tool call or (tool None) the final text."""

    thinking: str
    tool: str | None = None
    input: Callable[[State], dict[str, Any]] | None = None
    text: Callable[[State], str] | None = None


@dataclass
class State:
    user_text: str
    results: list[dict[str, Any]]  # tool results so far, parsed JSON (or {"raw": text})
    active: str | None = None  # "Active search: s2." from the chat state

    def last(self, key: str, default: Any = None) -> Any:
        for r in reversed(self.results):
            if r.get(key) not in (None, "", []):
                return r[key]
        return default

    @property
    def handle(self) -> str:
        return self.last("search_id", self.active or "s1")


GOLF_CARD = {
    "label": "Golf course",
    "features": ["large mown grass fairways", "sand bunkers", "putting greens with flags"],
    "look_alikes": ["parks", "sports fields", "cemeteries"],
    "typical_size_m": 800,
    "min_feature_m": 20,
}
SOLAR_CARD = {
    "label": "Solar farm",
    "features": ["rows of dark panels", "fenced rectangular fields", "access tracks between rows"],
    "look_alikes": ["greenhouses", "parking lots"],
    "typical_size_m": 400,
    "min_feature_m": 10,
    "volatile": True,
}


def _scope(
    title: str, words: str, regions: list[str], card: dict[str, Any], expected: int, **time: Any
) -> Callable[[State], dict]:
    return lambda s: {
        "search_id": "new", "title": title, "user_words": words, "regions": regions, "resolution_m": 40,
        "concept_card": card, "expected_results": expected, "expected_basis": "OSM count in the area",
        "visible": True, "visible_reason": "Hundreds of metres across with a distinct texture at 10 m.", **time,
    }  # fmt: skip


def _h(**kw: Any) -> Callable[[State], dict[str, Any]]:
    return lambda s: {"search_id": s.handle, **kw}


def _final_results(extra: str = "") -> Callable[[State], str]:
    def text(s: State) -> str:
        line = s.last("scope_line", "")
        shown = s.last("shown", 0)
        changed = s.last("changed")
        out = f"I found {shown} likely places. Scope: {line}." + (f" {changed}." if changed else "")
        return out + (f" {extra}" if extra else "")

    return text


CP2 = [
    Step("The user wants golf courses in one county. I open a search; a county needs a polygon.", "set_scope",
         _scope("Golf courses", "golf courses in Middlesex County, Massachusetts", ["Middlesex County, Massachusetts"],
                GOLF_CARD, 40)),
    Step("set_scope says the county needs a polygon. I build it from the OSM admin boundary.", "set_polygon",
         _h(label="Middlesex County, MA",
            parts=[{"strategy": "admin", "query": "Middlesex County, Massachusetts", "country": "US"}])),
    Step("Now examples from OSM with the golf course tag.", "find_examples",
         _h(source="osm", osm_tags=["leisure=golf_course"])),
    Step("Enough accepted examples in several areas. I run the initial search.", "search", _h(type="initial")),
    Step("I check every result on images.", "check", _h(target="results")),
    Step("Several results look like parks. I refine with logistic regression on these labels.", "search",
         _h(type="refine")),
    Step("I check the new places of the refined round.", "check", _h(target="results")),
    Step("The refined round looks right. I show it.", "show", _h()),
    Step("Done; I write the final message with the scope line and what changed.", text=_final_results()),
]  # fmt: skip

CANT_ANSWER = [
    Step("Solar farms in Kenya. I check whether that area is searchable.", "set_scope",
         _scope("Solar farms", "solar farms in Kenya", ["Kenya"], SOLAR_CARD, 20)),
    Step("Not searchable; I say why.", text=lambda s: s.last("reason") or "This area is not in my searchable range."),
]  # fmt: skip

QUESTION = [
    Step("Georgia could be the US state or the country. set_scope will tell.", "set_scope",
         _scope("Parks", "parks in Georgia", ["Georgia"], {**GOLF_CARD, "label": "Park"}, 50)),
    Step("Ambiguous; I ask.", text=lambda s: "Which Georgia do you mean: " + " or ".join(
        s.last("candidates", ["the US state", "the country"])) + "?"),
]  # fmt: skip


def _other_year(year: str) -> list[Step]:
    return [
        Step(f"The user asks for {year}: an older-year search.", "set_scope",
             _scope("Solar farms", f"solar farms in Rhode Island in {year}", ["Rhode Island"], SOLAR_CARD, 30,
                    kind="older_year", year=int(year))),
        Step("Examples from OSM.", "find_examples", _h(source="osm", osm_tags=["power=plant", "plant:source=solar"])),
        Step("Initial search on that year.", "search", _h(type="initial")),
        Step("Check the results.", "check", _h(target="results")),
        Step("Show them.", "show", _h()),
        Step("Final message, naming the year.", text=_final_results()),
    ]  # fmt: skip


def _since_year(year: str) -> list[Step]:
    return [
        Step(f"The user asks what is new since {year}: a change search.", "set_scope",
             _scope("New solar farms", f"new solar farms in Rhode Island since {year}", ["Rhode Island"], SOLAR_CARD,
                    30, kind="change", year_from=int(year), direction="gained")),
        Step("Examples from OSM.", "find_examples", _h(source="osm", osm_tags=["power=plant", "plant:source=solar"])),
        Step("Change search.", "search", _h(type="initial")),
        Step("Check the results.", "check", _h(target="results")),
        Step("Show them.", "show", _h()),
        Step("Final message, naming both years.", text=_final_results()),
    ]  # fmt: skip


def _energy(min_mw: int, year: str) -> list[Step]:
    """Capacity and build year (D49): a change search since the year, then show with an energy filter."""

    def final(s: State) -> str:
        e = s.last("energy") or {}
        return (f"I found {s.last('shown', 0)} solar farms over {min_mw} MW built after {year}: "
                f"{e.get('registry', 0)} matched a plant in the EIA registry, {e.get('estimated', 0)} estimated from "
                f"their outline. Scope: {s.last('scope_line', '')}.")  # fmt: skip

    return [
        Step(f"Solar farms by capacity and build year: a change search since {year}, then show with an energy filter.",
             "set_scope", _scope("Large new solar farms", f"solar farms over {min_mw} MW built after {year} in Texas",
                                 ["Texas"], SOLAR_CARD, 50, kind="change", year_from=int(year), direction="gained")),
        Step("Examples from OSM.", "find_examples", _h(source="osm", osm_tags=["power=plant", "plant:source=solar"])),
        Step("Change search.", "search", _h(type="initial")),
        Step("Check the results.", "check", _h(target="results")),
        Step(f"Show only plants over {min_mw} MW built after {year}.", "show",
             _h(energy={"kinds": ["solar"], "min_mw": min_mw, "built_after": int(year)})),
        Step("Final message with the counts.", text=final),
    ]  # fmt: skip


FOLLOW_REFINE = [
    Step("A follow-up on the active search: first its record.", "find_feedback", _h()),
    Step("The user wants better matches; I diagnose before changing anything.", "find_feedback", _h(diagnosis={
        "wants": "Better matches in the same search.", "complaint": "wrong_things", "caused_by": "search",
        "evidence": "The user asked to refine the latest round.", "keep": "Scope and examples.",
        "change": "Refine with logistic regression on this search's labels."})),
    Step("Diagnosis accepted; I refine.", "search", _h(type="refine")),
    Step("I check the new places.", "check", _h(target="results")),
    Step("I show the refined round.", "show", _h()),
    Step("Final message.", text=_final_results()),
]  # fmt: skip

NEW_IN_CHAT = [
    Step("A different thing in a different place: a new search, not a follow-up.", "set_scope",
         _scope("Solar farms", "now solar farms in Vermont", ["Vermont"], SOLAR_CARD, 30)),
    Step("Examples from OSM.", "find_examples", _h(source="osm", osm_tags=["plant:source=solar"])),
    Step("Initial search.", "search", _h(type="initial")),
    Step("Check the results.", "check", _h(target="results")),
    Step("Show them.", "show", _h()),
    Step("Final message; this opened a new search.", text=_final_results()),
]  # fmt: skip

UNCLEAR = [
    Step(
        "I cannot tell which search or what change is meant; I ask.",
        text=lambda s: "Do you mean the golf courses or the solar farms, and what should I change?",
    )
]

FILE_REQUEST = [
    Step("The user wants a report of the results. make_file writes it; the app shows the download cards.", "make_file",
         _h(formats=["pdf", "csv"], summary="Golf courses found by satellite similarity, each checked on an image. "
            "Parks and sports fields were the main look-alikes.")),
    Step("Files written; I say in one line what they hold.",
         text=lambda s: "The PDF report and a CSV of the " + str(next(
             (f["places"] for f in s.last("files", [])), 0)) + " places are under this answer."),
]  # fmt: skip

PLAIN = [Step("Nothing to search here.", text=lambda s: "Tell me what to look for and where, e.g. golf courses in MA.")]


def pick(user_text: str) -> tuple[str, list[Step]]:
    t = user_text.lower().strip()
    if t.startswith("refine"):
        return "follow_refine", FOLLOW_REFINE
    if "vermont" in t:
        return "new_in_chat", NEW_IN_CHAT
    if "other ones" in t:
        return "unclear", UNCLEAR
    if "golf" in t and "middlesex" in t:
        return "cp2", CP2
    if "kenya" in t:
        return "cant_answer", CANT_ANSWER
    if "georgia" in t:
        return "question", QUESTION
    if re.search(r"\b(pdf|report|spreadsheet|excel|file)\b", t):
        return "file_request", FILE_REQUEST
    if m := re.search(r"\b(?:over|above|more than)\s+(\d+)\s*mw\b.*\bafter (20[12][0-9])\b", t):
        return "energy", _energy(int(m.group(1)), m.group(2))
    if (m := re.search(r"\bsince (20[12][0-9])\b", t)) and m.group(1) != "2025":
        return "since_year", _since_year(m.group(1))
    if (m := re.search(r"\b(20[12][0-9])\b", t)) and m.group(1) != "2025":
        return "other_year", _other_year(m.group(1))
    return "plain", PLAIN


# ---- reading the conversation --------------------------------------------------------------------------------------


def _blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b if isinstance(b, dict) else b.model_dump() for b in content or []]


def _result_json(block: dict[str, Any]) -> dict[str, Any]:
    c = block.get("content")
    text = c if isinstance(c, str) else "".join(b.get("text", "") for b in _blocks(c) if b.get("type") == "text")
    try:
        out = json.loads(text)
        return out if isinstance(out, dict) else {"raw": text}
    except ValueError:
        return {"raw": text, "status": "error" if block.get("is_error") else None}


def read(messages: list[dict[str, Any]]) -> tuple[str, int, State]:
    """(newest user text, assistant turns so far, tool results) from the request's messages."""
    user_texts, results, turns = [], [], 0
    for m in messages:
        blocks = _blocks(m.get("content"))
        if m.get("role") == "assistant":
            turns += 1
            continue
        texts = [b["text"] for b in blocks if b.get("type") == "text"]
        if texts and not any(b.get("type") == "tool_result" for b in blocks):
            user_texts.append("\n".join(texts))
        results += [_result_json(b) for b in blocks if b.get("type") == "tool_result"]
    user = user_texts[-1] if user_texts else ""
    active = m[1] if (m := re.search(r"Active search: (s[1-9][0-9]*)\.", user)) else None
    if m := re.search(r"<user_message>\s*(.*?)\s*</user_message>", user, re.S):  # the loop's chat state wraps it
        user = m[1]
    return user, turns, State(user, results, active)


# ---- responses -----------------------------------------------------------------------------------------------------


class Messages:
    def __init__(self, owner: ScriptedAnthropic) -> None:
        self.owner = owner

    async def create(self, **params: Any) -> BetaMessage:
        return self.owner.respond(params)

    def stream(self, **params: Any) -> ScriptedStream:
        return ScriptedStream(self.owner.respond(params))


class ScriptedStream:
    """Async context manager like the SDK's message stream: iterate raw events, then get_final_message()."""

    def __init__(self, message: BetaMessage) -> None:
        self.message = message

    async def __aenter__(self) -> ScriptedStream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def __aiter__(self) -> AsyncIterator[BetaRawMessageStreamEvent]:
        return self._events()

    async def _events(self) -> AsyncIterator[BetaRawMessageStreamEvent]:
        m = self.message.model_dump()
        start: dict[str, Any] = {**m, "content": [], "stop_reason": None, "usage": {**m["usage"], "output_tokens": 1}}
        yield _EVENT.validate_python({"type": "message_start", "message": start})
        for i, b in enumerate(m["content"]):
            first: dict[str, Any]
            deltas: list[dict[str, Any]]
            if b["type"] == "thinking":
                first = {"type": "thinking", "thinking": "", "signature": ""}
                deltas = [{"type": "thinking_delta", "thinking": w} for w in re.findall(r"\S+\s*", b["thinking"])]
                deltas.append({"type": "signature_delta", "signature": b["signature"]})
            elif b["type"] == "text":
                first = {"type": "text", "text": ""}
                deltas = [{"type": "text_delta", "text": w} for w in re.findall(r"\S+\s*", b["text"])]
            else:
                first = {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}
                deltas = [{"type": "input_json_delta", "partial_json": json.dumps(b["input"])}]
            yield _EVENT.validate_python({"type": "content_block_start", "index": i, "content_block": first})
            for d in deltas:
                yield _EVENT.validate_python({"type": "content_block_delta", "index": i, "delta": d})
            yield _EVENT.validate_python({"type": "content_block_stop", "index": i})
        usage = {"output_tokens": m["usage"]["output_tokens"]}
        delta = {"stop_reason": m["stop_reason"], "stop_sequence": None}
        yield _EVENT.validate_python({"type": "message_delta", "delta": delta, "usage": usage})
        yield _EVENT.validate_python({"type": "message_stop"})

    async def get_final_message(self) -> BetaMessage:
        return self.message


class _Beta:
    def __init__(self, messages: Messages) -> None:
        self.messages = messages


class ScriptedAnthropic:
    """The scripted stand-in for anthropic.AsyncAnthropic: `.messages` (= `.beta.messages`, what the Meter takes as
    `messages=`) with `create` and `stream`."""

    def __init__(self) -> None:
        self.messages = Messages(self)
        self.beta = _Beta(self.messages)
        self.calls: list[dict[str, Any]] = []  # (script, step, tool) per response, for tests

    def respond(self, params: dict[str, Any]) -> BetaMessage:
        user, turns, state = read(params.get("messages", []))
        name, script = pick(user)
        last = state.results[-1] if state.results else {}
        failed = turns > 0 and last.get("status") in ("refused", "error")
        step = script[min(turns, len(script) - 1)]
        if failed:
            why = last.get("next") or last.get("raw") or "a tool did not work"
            step = Step("A tool refused or failed; I stop.", text=lambda s, w=why: f"I could not finish: {w}")
        elif state.results and last.get("search_possible") is False and step.tool:
            step = Step("set_scope says the search is not possible; I answer at once.",
                        text=lambda s: s.last("reason") or "I cannot search this.")  # fmt: skip
        no_tools = ("tools" in params and not params["tools"]) or (params.get("tool_choice") or {}).get(
            "type"
        ) == "none"
        if step.tool and no_tools:  # "reply now": tool_choice none (same tools) or no tools
            step = Step("I must reply now, without tools.", text=lambda s: s.last("reason") or s.last("next") or "")
        content: list[dict[str, Any]] = []
        if params.get("thinking") and params["thinking"].get("type") != "disabled":
            content.append({"type": "thinking", "thinking": step.thinking, "signature": "scripted-" + uuid.uuid4().hex})
        if step.tool and step.input:
            tool_id = "toolu_scripted_" + uuid.uuid4().hex[:20]
            content.append({"type": "tool_use", "id": tool_id, "name": step.tool, "input": step.input(state)})
        else:
            content.append({"type": "text", "text": step.text(state) if step.text else ""})
        prompt = max(200, len(json.dumps(params, default=str)) // 4)
        cache_write = int(prompt * 0.7) if turns == 0 else 0  # the system prompt + tools are cached on the first call
        cache_read = 0 if turns == 0 else int(prompt * 0.8)
        usage = {
            "input_tokens": prompt - cache_write - cache_read, "output_tokens": max(20, len(json.dumps(content)) // 4),
            "cache_creation_input_tokens": cache_write, "cache_read_input_tokens": cache_read,
        }  # fmt: skip
        msg = BetaMessage.model_validate(
            {
                "id": "msg_scripted_" + uuid.uuid4().hex, "type": "message", "role": "assistant",
                "model": params.get("model", "scripted"), "content": content,
                "stop_reason": "tool_use" if step.tool else "end_turn", "stop_sequence": None, "usage": usage,
            }
        )  # fmt: skip
        self.calls.append({"script": name, "step": turns, "tool": step.tool if msg.stop_reason == "tool_use" else None})
        log.info("scripted response", extra={"script": name, "step": turns, "tool": self.calls[-1]["tool"]})
        return msg
