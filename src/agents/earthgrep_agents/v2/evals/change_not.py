"""Experiment E6: a change round with and without a `was_not` condition (SearchIn.was_not, Anthony's idea, 11 Nov 2026).

    python -m earthgrep_agents.v2.evals.change_not --chat CHAT_ID --search s4 --not s6 [--top 20] [--out e6.json]

Runs inside the agents container of a stack (its DATABASE_URL, search service, Anthropic key). The first initial
round of change search `--search` is run again through POST /v1/change twice, with the agent's ranking: as it ran,
and with search `--not` added as "was not that thing in the earlier year" (the line of its examples then, as
search(was_not=...) builds it). The union of both lists is checked by the real HaikuChecker three times:
- became: the before/after pair against the search's concept card (the agent's own result check);
- was: the before photo alone against the `was` search's card ("was farmland"), when the round has one;
- not: the before photo alone against the `--not` search's card ("was forest": the places the condition should drop).
Reports per variant: places found, and how many Haiku called sure or likely yes on each question. Writes nothing to
the chat; about $0.002 per check.
"""

import argparse
import asyncio
import json
import sys
import uuid
from typing import Any
from uuid import UUID

from earthgrep.agent_schemas import CheckLabel, LlmPurpose, Round, Scope, Search
from earthgrep.runlog import get_logger, run
from earthgrep.search_v2 import ChangeRequest
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import CallContext, CheckRequest, ToolContext
from earthgrep_agents.v2.evals.change_rank import RANKS, round_requests, site_item
from earthgrep_agents.v2.tools.search import Was, accepted_examples, change_rank, was_condition

log = get_logger("change_not")
YES = (CheckLabel.sure_yes, CheckLabel.likely_yes)
VARIANTS = ("as_ran", "was_not")


async def not_requests(
    ctx: ToolContext, search: Search, scope: Scope, rnd: Round, other: Search, top: int
) -> tuple[list[ChangeRequest], float]:
    """The round's request (the agent's ranking for its direction) without and with `other` as a was_not condition."""
    assert rnd.change is not None
    assert rnd.year_from is not None
    reqs = await round_requests(ctx, search, scope, rnd, top)
    req = reqs[RANKS.index(change_rank("auto", rnd.change.direction))]
    # The "was" condition turned into a maximum, as search(was_not=...) builds it (Was.negate). Built this way so this
    # file also runs as a script on a stack that predates was_not (piped into the container, no deploy).
    w = Was(other.handle, accepted_examples(await ctx.store.get_places(other.id)), "earlier")
    cond, line, _ = await was_condition(ctx, scope, w, rnd.year_from)
    cond = cond.model_copy(update={"min": None, "max": line})
    return [req, req.model_copy(update={"conditions": [*req.conditions, cond]})], line


async def compare(chat_id: UUID, handle: str, not_handle: str, top: int) -> dict[str, Any]:
    import anthropic

    from earthgrep.chats_pg import PostgresChatStore
    from earthgrep_agents.v2.checker import HaikuChecker, ToolsChipSource
    from earthgrep_agents.v2.fakes import ListSink
    from earthgrep_agents.v2.meter import AnthropicMeter, Ledger
    from earthgrep_agents.v2.search_client import HttpSearchV2

    s = AgentSettings()
    if not s.database_url:
        sys.exit("DATABASE_URL is not set: run this inside the agents container")
    store = await PostgresChatStore.connect(s.database_url, min_size=0)
    search_api = HttpSearchV2(s.search_url, s.search_internal_token)
    ledger = Ledger(None)
    meter = AnthropicMeter(anthropic.AsyncAnthropic().beta.messages, ledger)  # ty: ignore[invalid-argument-type]
    checker = HaikuChecker(meter, ToolsChipSource(), s)
    try:
        ctx = ToolContext(
            job_id=f"e6-{uuid.uuid4().hex[:8]}", user_id="e6", chat_id=chat_id, message_id=uuid.uuid4(),
            store=store, search=search_api, checker=checker, meter=meter, events=ListSink(), settings=s,
        )  # fmt: skip
        searches = {x.handle: x for x in await store.list_searches(chat_id)}
        search, other = searches.get(handle), searches.get(not_handle)
        if search is None or other is None or search.concept_card is None or other.concept_card is None:
            sys.exit(f"{handle} or {not_handle} is not a search with a concept card in this chat")
        rounds = [r for r in await store.list_rounds(search.id) if r.change and r.type.value == "initial"]
        if not rounds:
            sys.exit(f"{handle} has no initial change round")
        rnd = rounds[0]
        assert rnd.change is not None
        assert rnd.year_from is not None
        scope = await store.get_scope(rnd.scope_id)
        assert scope is not None
        reqs, line = await not_requests(ctx, search, scope, rnd, other, top)
        resps = [await search_api.change(r) for r in reqs]
        items = {site_item(site).place_id: site_item(site) for r in resps for site in r.sites}
        call = CallContext(user_id="e6", purpose=LlmPurpose.check, job_id=ctx.job_id, search_id=search.id)

        async def labels(req: CheckRequest) -> dict[UUID, CheckLabel | None]:
            return {v.place_id: v.label for v in await checker.check(call, req)}

        found = list(items.values())
        checks = {
            "became": await labels(
                CheckRequest(
                    card=search.concept_card,
                    items=found,
                    year=rnd.year,
                    year_from=rnd.year_from,
                    direction=rnd.change.direction,
                )
            ),
            "not": await labels(CheckRequest(card=other.concept_card, items=found, year=rnd.year_from)),
        }
        was = searches.get(rnd.change.was) if rnd.change.was else None
        if was is not None and was.concept_card is not None:
            checks["was"] = await labels(CheckRequest(card=was.concept_card, items=found, year=rnd.year_from))
        out: dict[str, Any] = {
            "chat": str(chat_id), "search": handle, "title": search.title, "not": not_handle,
            "not_title": other.title, "was": rnd.change.was, "years": f"{rnd.year_from}->{rnd.year}",
            "not_max": line, "top": top, "checked": len(found),
        }  # fmt: skip
        for name, r in zip(VARIANTS, resps, strict=True):
            ids = [site_item(site).place_id for site in r.sites]
            row = {"sites": len(ids)}
            for q, lab in checks.items():
                row[q] = sum(lab.get(i) in YES for i in ids)
            if "was" in checks:
                row["became_and_was"] = sum(checks["became"].get(i) in YES and checks["was"].get(i) in YES for i in ids)
            out[name] = row
        log.info("e6", extra=out)
    finally:
        await store.close()
    return out | {"usd": round(sum(x.usd for x in ledger.rows), 4), "calls": len(ledger.rows)}


def table(out: dict[str, Any]) -> str:
    lines = [
        f"{out['search']} {out['title']} {out['years']}, top {out['top']}; was_not = {out['not']} {out['not_title']}"
        f" (line {out['not_max']:.3f}); yes = sure or likely yes by Haiku",
        "",
        f"{'':<10} {'places':>7} {'became':>7} {'was':>5} {'b+was':>6} {'not':>5}",
    ]
    for name in VARIANTS:
        r = out[name]
        lines.append(
            f"{name:<10} {r['sites']:>7} {r['became']:>7} {r.get('was', '-'):>5} {r.get('became_and_was', '-'):>6}"
            f" {r['not']:>5}"
        )
    lines += ["", "became: became the thing on the before/after pair. was: the `was` thing on the before photo.",
              "b+was: both. not: the --not thing on the before photo (lower is better).",
              f"${out['usd']} in {out['calls']} calls"]  # fmt: skip
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    p.add_argument("--chat", required=True, type=UUID)
    p.add_argument("--search", required=True, help="the change search, e.g. s4")
    p.add_argument("--not", dest="not_", required=True, help="the search to add as was_not, e.g. s6")
    p.add_argument("--top", type=int, default=20)
    p.add_argument("--out", default=None)
    a = p.parse_args(argv)
    with run() as run_id:
        out = asyncio.run(compare(a.chat, a.search, a.not_, a.top)) | {"run_id": run_id}
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1, default=str)
    print(table(out))


if __name__ == "__main__":
    main()
