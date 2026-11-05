"""P52 policy evals, offline: every case runs the worker's v2 path in-process on fakes (scripted model behind the
real Meter, FakeSearch, FakeChecker, in-memory chats, fakeredis) and is judged by earthgrep_agents.v2.evals.rules.

    uv run python -m earthgrep_agents.v2.evals.policy [--case NAME] [--out evals.json]

A case is one chat with one or more user messages, each with what must hold (`Expect`). Checked on every message:
the events rules (final kind, tools in order, round types, caps, show filter, year 2025, no spend after
search_possible=false, scope and resolution named), the chat rules (both messages stored, labels stay in their
search) and the ledger rules (agent rows booked to the user, unique ids, sum = the message's cost). The same cases
run live on dev (P52 part 2) with the real models, where only the rules, not the exact tool order, must hold.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID

from earthgrep.agent_schemas import FinalKind, Message, MessageStatus, Tier
from earthgrep.chats import ChatStore, InMemoryChatStore, new_id, utcnow
from earthgrep.runlog import get_logger, run
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.evals.rules import Expect, check_chat, check_events, check_ledger

log = get_logger("policy_evals")
USER = "eval-user"
CP2 = ("set_scope", "set_polygon", "find_examples", "search", "check", "search", "check", "show")


@dataclass(frozen=True)
class Turn:
    text: str
    expect: Expect
    final_contains: tuple[str, ...] = ()  # words the final message must contain
    searches_after: int | None = None  # searches in the chat after this message (routing: same search or a new one)


@dataclass(frozen=True)
class Case:
    name: str
    turns: tuple[Turn, ...]
    searches: int | None = None  # searches in the chat at the end


CASES: tuple[Case, ...] = (
    Case("new_search_polygon_lr", (Turn(
        "golf courses in Middlesex County, Massachusetts",
        Expect(kind=FinalKind.results, tools=CP2, round_types=("initial", "refine"), polygon=True, shown_min=1,
               tiers=frozenset({Tier.sure_yes})),
        ("2025", "40 m", "Changed since round 1"),
    ),), searches=1),
    Case("cant_answer_outside_coverage", (Turn(
        "solar farms in Kenya", Expect(kind=FinalKind.cant_answer, tools=("set_scope",), round_types=()),
    ),), searches=1),
    Case("older_year_search", (Turn(
        "solar farms in Rhode Island in 2019",
        Expect(kind=FinalKind.results, tools=("set_scope", "find_examples", "search", "check", "show"),
               round_types=("initial",), polygon=False, shown_min=1),
        ("2019", "40 m"),
    ),), searches=1),
    Case("change_search", (Turn(
        "new solar farms in Rhode Island since 2018",
        Expect(kind=FinalKind.results, tools=("set_scope", "find_examples", "search", "check", "show"),
               round_types=("initial",), polygon=False, shown_min=1),
        ("2018 → 2025", "40 m"),
    ),), searches=1),
    Case("ambiguous_place_asks", (Turn(
        "parks in Georgia", Expect(kind=FinalKind.question, tools=("set_scope",), round_types=()),
    ),)),
    Case("plain_reply_no_tools", (Turn("hello", Expect(kind=FinalKind.reply, tools=(), round_types=())),), searches=0),
    Case("second_request_new_search", (
        Turn("solar farms in Rhode Island in 2019", Expect(kind=FinalKind.results, round_types=("initial",))),
        Turn("golf courses in Middlesex County, Massachusetts",
             Expect(kind=FinalKind.results, round_types=("initial", "refine"), polygon=True)),
    ), searches=2),
    # routing without a click (no search_id from the app): rules 3, 4 and 5
    Case("routing_without_click", (
        Turn("golf courses in Middlesex County, Massachusetts", Expect(kind=FinalKind.results, tools=CP2),
             searches_after=1),
        Turn("refine it", Expect(kind=FinalKind.results, tools=("find_feedback", "find_feedback", "search", "check",
             "show"), round_types=("refine",)), searches_after=1),
        Turn("now solar farms in Vermont", Expect(kind=FinalKind.results, tools=("set_scope", "find_examples",
             "search", "check", "show"), round_types=("initial",)), ("Vermont",), searches_after=2),
        Turn("what about the other ones?", Expect(kind=FinalKind.question, tools=(), round_types=()),
             searches_after=2),
    ), searches=2),
    # a file only through make_file: a report request on an earlier search writes it (no find_feedback first), ...
    Case("file_request_makes_file", (
        Turn("golf courses in Middlesex County, Massachusetts", Expect(kind=FinalKind.results, tools=CP2)),
        Turn("write a PDF report on the initial findings", Expect(kind=FinalKind.reply, tools=("make_file",),
             round_types=(), files_min=2), ("PDF report",), searches_after=1),
    ), searches=1),
    # ... and before any search there is nothing to put in a file: no file, no made-up name
    Case("file_request_without_results", (Turn(
        "write a PDF report on the initial findings", Expect(kind=FinalKind.reply, round_types=()),
    ),), searches=0),
)  # fmt: skip


@dataclass
class TurnResult:
    case: str
    turn: int
    text: str
    kind: str | None
    tools: list[str]
    cost_usd: float
    ledger_rows: int
    failures: list[str] = field(default_factory=list)


async def _chat_detail(store: ChatStore, chat_id: UUID) -> dict[str, Any]:
    searches = []
    for s in await store.list_searches(chat_id):
        rounds = await store.list_rounds(s.id)
        searches.append(
            {
                "search": s.model_dump(mode="json"),
                "latest_round": rounds[-1].model_dump(mode="json") if rounds else None,
                "results": [],
                "places": [p.model_dump(mode="json") for p in await store.get_places(s.id)],
                "labels": [lab.model_dump(mode="json") for lab in await store.labels_for_search(s.id)],
            }
        )
    msgs = [m.model_dump(mode="json") for m in await store.list_messages(chat_id)]
    return {"chat": {"id": str(chat_id)}, "messages": msgs, "searches": searches}


async def run_case(case: Case) -> list[TurnResult]:
    import fakeredis

    from earthgrep import jobs
    from earthgrep_agents.v2 import job as v2job
    from earthgrep_agents.v2.meter import Ledger

    r, store = fakeredis.FakeAsyncRedis(), InMemoryChatStore()
    s = AgentSettings(_env_file=None, fakes=True, AGENT_POLYGONS=True, AGENT_HARNESS="v2")
    ctx: dict[str, Any] = {"redis": r, "ledger": Ledger(None)}
    await v2job.startup_v2(ctx, s)
    ctx["chats"] = store
    chat = await store.create_chat(USER)
    out: list[TurnResult] = []
    for i, turn in enumerate(case.turns, 1):
        job_id = f"{case.name}-{i}"
        await jobs.create_job(r, job_id=job_id, session_id="eval", conversation_id=str(chat.id),
                              client_msg_id=str(new_id()), text=turn.text, user_id=USER)  # fmt: skip
        now = utcnow()
        await store.add_message(Message(id=new_id(), chat_id=chat.id, role="user", text=turn.text, job_id=job_id,
                                        created_at=now - timedelta(milliseconds=1)))  # fmt: skip
        await store.add_message(Message(id=new_id(), chat_id=chat.id, role="agent", job_id=job_id,
                                        status=MessageStatus.queued, created_at=now))  # fmt: skip
        await v2job.run_job_v2(ctx, job_id, await jobs.get_meta(r, job_id) or {}, s)
        job = await jobs.get_job(r, job_id) or {}
        msg = await store.message_for_job(job_id)
        cost = float(msg.cost_usd or 0) if msg else 0.0
        job |= {"events": await jobs.get_events(r, job_id), "cost_usd": cost}
        rows = [x.model_dump(mode="json") for x in ctx["ledger"].rows if x.job_id == job_id]
        fails = check_events(job, turn.expect)
        fails += check_chat(await _chat_detail(store, chat.id), job)
        if turn.expect.kind is not FinalKind.reply or rows:
            fails += [f"ledger: {b}" for b in check_ledger(rows, user_id=USER, cost_usd=cost)]
        final = next((e["data"] for e in job["events"] if e["type"] == "final"), {})
        fails += [f"final text lacks {w!r}" for w in turn.final_contains if w not in final.get("text", "")]
        n = len(await store.list_searches(chat.id))
        if turn.searches_after is not None and n != turn.searches_after:
            fails.append(f"{n} searches after this message, want {turn.searches_after}")
        tools = [e["data"]["tool"] for e in job["events"] if e["type"] == "tool_start"]
        out.append(TurnResult(case.name, i, turn.text, final.get("kind"), tools, cost, len(rows), fails))
    if case.searches is not None and len(await store.list_searches(chat.id)) != case.searches:
        out[-1].failures.append(f"chat has {len(await store.list_searches(chat.id))} searches, want {case.searches}")
    return out


async def run_all(names: list[str] | None = None) -> list[TurnResult]:
    res: list[TurnResult] = []
    for c in CASES:
        if not names or c.name in names:
            res += await run_case(c)
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", action="append")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    with run() as run_id:
        res = asyncio.run(run_all(a.case))
        bad = [x for x in res if x.failures]
        for x in res:
            print(f"{'FAIL' if x.failures else 'ok  '} {x.case}#{x.turn} {x.kind} ${x.cost_usd:.3f} {x.tools}")
            for f in x.failures:
                print(f"       {f}")
        log.info("policy evals", extra={"turns": len(res), "failed": len(bad)})
        print(f"run_id {run_id}: {len(res) - len(bad)}/{len(res)} turns pass")
        if a.out:
            with open(a.out, "w") as f:
                json.dump({"run_id": run_id, "turns": [x.__dict__ for x in res]}, f, indent=1)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
