"""Rule checks on a finished v2 agent turn (P40b end-to-end test, P52 policy evals).

The same checks run everywhere a turn can be observed: on the job's events (`GET /jobs/{id}`, the P06 fixtures, an
in-process run on fakes), on the chat detail (`GET /chats/{id}`) and on the ledger rows (`llm_calls`). Each function
returns a list of failures (empty = passes) instead of raising, so one run reports everything that is wrong.

Rules (docs/agent/README.md "Evals"; final proposal 29 Oct): one final event, last; year always 2025; at most 500
potential results and 250 shown; "sure no" hidden by default; check scores match their labels; no label crosses
searches; no search spend after `search_possible=false` or on a can't-answer turn; the final message names scope and
resolution; the final message claims no file that make_file did not write (a `file` event); the turn stays inside
its $ budget; every ledger row is booked to a user and its message.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from earthgrep.agent_schemas import (
    CHECK_SCORES,
    MAX_POTENTIAL,
    MAX_SHOWN,
    SHOW_TIERS,
    YEAR,
    YEARS,
    CheckLabel,
    EventType,
    FinalKind,
    LlmPurpose,
    ShowFilter,
    Tier,
)

Event = Mapping[str, Any]
SPEND_TOOLS = frozenset({"find_examples", "search", "check", "show"})  # tools that cost search or Haiku time
# A file the agent says it made: a file name ("arizona_solar_farms_report.pdf") or "I wrote/saved/attached ... report".
# Only make_file makes files: a name must be one of the turn's `file` events, a claim needs at least one.
_FILE_NAME = re.compile(r"\b[\w-]+\.(?:pdf|xlsx?|docx?|csv|json|geojson|kml|kmz|png|jpe?g|zip|html?|pptx?)\b", re.I)
_FILE_VERB = re.compile(
    r"\bI(?:'ve| have)?\s+(?:just\s+)?(?:wrote|written|made|created|generated|saved|attached|exported|prepared)\b"
    r"[^.\n]{0,40}?\b(?:pdf|report|file|spreadsheet|attachment|document|excel)s?\b",
    re.I,
)


def claimed_files(text: str, made: Iterable[str] = ()) -> list[str]:
    """The phrases of a final message that claim a file no `file` event backs: names not in `made`, and "I wrote the
    PDF report" when nothing was made."""
    names = set(made)
    out = [m.group(0) for m in _FILE_NAME.finditer(text) if m.group(0) not in names]
    return out + ([] if names else [m.group(0) for m in _FILE_VERB.finditer(text)])


@dataclass(frozen=True)
class Expect:
    """What a scripted or eval turn should do. None/empty = not checked."""

    kind: FinalKind | None = None
    tools: Sequence[str] = ()  # these tools in this order (others may come in between)
    round_types: Sequence[str] = ()  # e.g. ("initial", "refine")
    polygon: bool | None = None  # the turn's last scope is a polygon
    shown_min: int | None = None  # at least this many places shown
    tiers: frozenset[Tier] = field(default_factory=frozenset)  # these tiers appear among the last round's results
    files_min: int | None = None  # at least this many files made (file events)


def _of(events: Iterable[Event], t: EventType) -> list[Mapping[str, Any]]:
    return [e["data"] for e in events if e["type"] == t]


def _subsequence(want: Sequence[str], got: Sequence[str]) -> bool:
    it = iter(got)
    return all(any(g == w for g in it) for w in want)


def _round_tiers(events: Sequence[Event]) -> dict[str, dict[str, str]]:
    """round_id -> place_id -> tier: the last round event of each round, unchecked places filled from check_result."""
    tiers: dict[str, dict[str, str]] = {}
    for r in _of(events, EventType.round):
        tiers[str(r["round_id"])] = {str(x["place_id"]): x["tier"] for x in r["results"]}
    latest: dict[tuple[str, str], str] = {}
    for c in _of(events, EventType.check_result):
        latest[(str(c["search_id"]), str(c["place_id"]))] = c["label"]
    search_of = {str(r["round_id"]): str(r["search_id"]) for r in _of(events, EventType.round)}
    for rid, places in tiers.items():
        for pid, t in places.items():
            if t == Tier.unchecked and (search_of[rid], pid) in latest:
                places[pid] = latest[(search_of[rid], pid)]
    return tiers


def check_events(job: Mapping[str, Any], expect: Expect | None = None) -> list[str]:
    """Rules on one finished job (`GET /jobs/{id}` body: status, cost_usd, events)."""
    ex = expect or Expect()
    events: list[Event] = sorted(job.get("events", []), key=lambda e: e["seq"])
    bad: list[str] = []
    if job.get("status") != "done":
        bad.append(f"job status {job.get('status')!r}, want 'done'")
    finals = _of(events, EventType.final)
    if len(finals) != 1:
        bad.append(f"{len(finals)} final events, want 1")
    elif events[-1]["type"] not in (EventType.final, EventType.cost, EventType.status):
        bad.append(f"last event is {events[-1]['type']!r}, want final (or cost/status after it)")
    final = finals[-1] if finals else {}
    kind = final.get("kind")
    if ex.kind is not None and kind != ex.kind:
        bad.append(f"final kind {kind!r}, want {ex.kind.value!r}")

    tools = [d["tool"] for d in _of(events, EventType.tool_start)]
    if ex.tools and not _subsequence(ex.tools, tools):
        bad.append(f"tools {tools}, want {list(ex.tools)} in this order")

    # G1: nothing that spends after set_scope said not possible
    seqs_not_possible = [
        e["seq"] for e in events if e["type"] == EventType.scope and e["data"]["scope"]["search_possible"] is False
    ]
    if seqs_not_possible:
        later = [
            e["data"]["tool"]
            for e in events
            if e["type"] == EventType.tool_start
            and e["seq"] > seqs_not_possible[0]
            and e["data"]["tool"] in SPEND_TOOLS
        ]
        if later:
            bad.append(f"tools after search_possible=false: {later}")
    rounds = _of(events, EventType.round)
    if kind == FinalKind.cant_answer and rounds:
        bad.append("can't-answer turn ran a search round (search spend)")

    scopes = _of(events, EventType.scope)
    if ex.polygon is not None:
        last_kind = scopes[-1]["scope"]["kind"] if scopes else None
        if (last_kind == "polygon") != ex.polygon:
            bad.append(f"last scope kind {last_kind!r}, want {'polygon' if ex.polygon else 'regions'}")
    for s in scopes:
        sy, sf = s["scope"].get("year", YEAR), s["scope"].get("year_from")
        if sy not in YEARS or (sf is not None and not (sf in YEARS and sf < sy)):
            bad.append(f"scope years {sf} -> {sy}, want served years (from before to)")

    # rounds: year, caps, ranks, tiers; one search per round
    round_search: dict[str, str] = {}
    by_round: dict[str, list[str]] = {}
    for r in rounds:
        rid = str(r["round_id"])
        round_search[rid] = str(r["search_id"])
        by_round.setdefault(rid, [])
        if r["type"] not in by_round[rid]:
            by_round[rid].append(r["type"])
        last = next((x["scope"] for x in reversed(scopes) if str(x["search_id"]) == str(r["search_id"])), None)
        if last is not None and (r.get("year", YEAR), r.get("year_from")) != (
            last.get("year", YEAR),
            last.get("year_from"),
        ):
            bad.append(f"round {r['n']}: years {r.get('year_from')} -> {r.get('year')} differ from its scope's")
        if len(r["results"]) > MAX_POTENTIAL:
            bad.append(f"round {r['n']}: {len(r['results'])} results > {MAX_POTENTIAL}")
        ranks = [x["rank"] for x in r["results"]]
        if len(set(ranks)) != len(ranks):
            bad.append(f"round {r['n']}: duplicate ranks")
        bad += [f"round {r['n']}: unknown tier {x['tier']!r}" for x in r["results"] if x["tier"] not in set(Tier)]
    types = [t for ts in by_round.values() for t in ts]
    if ex.round_types and types != list(ex.round_types):
        bad.append(f"round types {types}, want {list(ex.round_types)}")
    tiers = _round_tiers(events)
    if ex.tiers and rounds:
        last = set(tiers[str(rounds[-1]["round_id"])].values())
        if missing := {t.value for t in ex.tiers} - last:
            bad.append(f"tiers {sorted(missing)} missing from the last round")

    # checks: score matches label; a round's check belongs to that round's search (no label crosses searches)
    for c in _of(events, EventType.check_result):
        if c["label"] not in set(CheckLabel):
            bad.append(f"check label {c['label']!r} unknown")
        elif abs(c["score"] - CHECK_SCORES[CheckLabel(c["label"])]) > 1e-9:
            bad.append(f"check score {c['score']} does not match label {c['label']}")
        rid = c.get("round_id")
        if rid is not None and str(rid) in round_search and round_search[str(rid)] != str(c["search_id"]):
            bad.append(f"check of place {c['place_id']} is booked to another search than its round")

    # show: caps, filter, scope line
    shows = _of(events, EventType.show)
    for s in shows:
        ids = [str(p) for p in s["place_ids"]]
        if len(ids) > MAX_SHOWN:
            bad.append(f"show: {len(ids)} places > {MAX_SHOWN}")
        rt = tiers.get(str(s["round_id"]), {})  # empty: a round of an earlier message (show-only follow-up)
        if rt and (unknown := [p for p in ids if p not in rt]):
            bad.append(f"show: {len(unknown)} places not in round {s['round_id']}")
        allowed = set(SHOW_TIERS[ShowFilter(s["filter"])])
        if s["filter"] == ShowFilter.sure and s.get("note"):
            allowed.add(Tier.unsure)  # images too coarse for sure: unsure stay, the note says why
        if wrong := sorted({rt[p] for p in ids if p in rt and rt[p] not in allowed}):
            bad.append(f"show filter {s['filter']!r} shows tiers {wrong}")
    if ex.shown_min is not None and (not shows or len(shows[-1]["place_ids"]) < ex.shown_min):
        bad.append(f"shown {len(shows[-1]['place_ids']) if shows else 0}, want >= {ex.shown_min}")
    if kind == FinalKind.results and not shows:
        bad.append("final kind results without a show event")

    # final message: scope and resolution named
    if kind == FinalKind.results:
        line = final.get("scope_line") or (shows[-1]["scope_line"] if shows else "")
        years = [str(rounds[-1].get("year", YEAR))] if rounds else [str(YEAR)]
        if rounds and rounds[-1].get("year_from"):
            years.append(str(rounds[-1]["year_from"]))
        if not all(y in line for y in years) or not any(f"{m} m" in line for m in (40, 320)):
            bad.append(f"scope line {line!r} does not name year and resolution")
        if any(r["type"] == "refine" for r in rounds) and not final.get("changed"):
            bad.append("refined round without a 'changed' line in the final message")
    files = _of(events, EventType.file)
    if claims := claimed_files(final.get("text") or "", (f["name"] for f in files)):
        bad.append(f"final message claims a file make_file did not write: {claims}")
    if ex.files_min is not None and len(files) < ex.files_min:
        bad.append(f"{len(files)} files made, want >= {ex.files_min}")

    # cost inside the budget
    for c in _of(events, EventType.cost):
        if c["message_usd"] > c.get("budget_usd", 2.0) + 0.25:  # a running check always finishes: small overrun ok
            bad.append(f"message cost ${c['message_usd']:.2f} over budget ${c['budget_usd']:.2f}")
    return bad


def check_chat(detail: Mapping[str, Any], job: Mapping[str, Any] | None = None) -> list[str]:
    """Rules on `GET /chats/{id}` (ChatDetail) after a turn: both messages stored, labels stay in their search."""
    bad: list[str] = []
    msgs = detail.get("messages", [])
    roles = [m["role"] for m in msgs]
    if "user" not in roles or "agent" not in roles:
        bad.append(f"chat messages {roles}, want a user and an agent message")
    agent = [m for m in msgs if m["role"] == "agent"]
    if job is not None:
        finals = _of(job.get("events", []), EventType.final)
        mine = [m for m in agent if m.get("job_id") == job.get("job_id")]
        if not mine:
            bad.append("no agent message for this job")
        elif finals and mine[-1].get("kind") != finals[-1]["kind"]:
            bad.append(f"agent message kind {mine[-1].get('kind')!r}, final event {finals[-1]['kind']!r}")
    for sd in detail.get("searches", []):
        sid = str(sd["search"]["id"])
        if sd["search"].get("year", YEAR) not in YEARS:
            bad.append(f"search {sd['search']['handle']}: year {sd['search']['year']}")
        bad += [
            f"search {sd['search']['handle']}: label of another search ({lab['search_id']})"
            for lab in sd.get("labels", [])
            if str(lab["search_id"]) != sid
        ]
        bad += [
            f"search {sd['search']['handle']}: place of another search ({p['search_id']})"
            for p in sd.get("places", [])
            if str(p["search_id"]) != sid
        ]
        if len(sd.get("results", [])) > MAX_POTENTIAL:
            bad.append(f"search {sd['search']['handle']}: {len(sd['results'])} results > {MAX_POTENTIAL}")
        lr = sd.get("latest_round")
        if lr and lr["type"] == "refine" and len(lr["direction"]) != 65:
            bad.append(f"refine round direction has {len(lr['direction'])} numbers, want 65")
    return bad


def check_ledger(rows: Sequence[Mapping[str, Any]], *, user_id: str, cost_usd: float | None = None) -> list[str]:
    """Rules on the `llm_calls` rows of one agent message: at least one agent call, all booked to the user, ids unique,
    and their sum equals the cost the job reports (to the cent)."""
    bad: list[str] = []
    if not rows:
        return ["no llm_calls rows for this message"]
    if not any(r["purpose"] == LlmPurpose.agent for r in rows):
        bad.append("no llm_calls row with purpose 'agent'")
    if others := {r["user_id"] for r in rows} - {user_id}:
        bad.append(f"llm_calls booked to other users: {sorted(others)}")
    ids = [r["anthropic_id"] for r in rows]
    if len(set(ids)) != len(ids):
        bad.append("duplicate anthropic_id in llm_calls")
    if any(float(r["usd"]) < 0 for r in rows):
        bad.append("negative usd in llm_calls")
    total = sum(float(r["usd"]) for r in rows)
    if cost_usd is not None and abs(total - cost_usd) > 0.01:
        bad.append(f"ledger sum ${total:.4f} != job cost ${cost_usd:.4f}")
    return bad
