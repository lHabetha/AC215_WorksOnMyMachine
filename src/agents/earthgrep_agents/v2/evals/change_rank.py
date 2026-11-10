"""Experiment E5: change rounds ranked by the score change vs by the thing's score in its year (POST /v1/change rank).

    python -m earthgrep_agents.v2.evals.change_rank --chat CHAT_ID [--chat ...] [--top 20] [--out e5.json]

Runs inside the agents container of a stack (its DATABASE_URL, search service, Anthropic key). For every change
search of the chats, its first initial round is run again through POST /v1/change twice, with the same vector,
lines, regions and `was` condition: rank="change" (today) and rank="thing" (Linus, 10 Nov 2026: among the places
that changed, the ones most like the thing now). The union of both top lists is checked once with the real
HaikuChecker on before/after pairs against the search's concept card. Reports per round and ranking: yes (sure or
likely) in the top N, the overlap of the two lists, and the cost. Writes nothing to the chats; about $0.002 per
check (40 checks per round at --top 20).
"""

import argparse
import asyncio
import json
import sys
import uuid
from typing import Any
from uuid import UUID

from earthgrep.agent_schemas import CheckLabel, LlmPurpose, Round, Scope, Search, layer_name
from earthgrep.runlog import get_logger, run
from earthgrep.search_v2 import ChangeRequest, ChangeSite
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import CallContext, CheckItem, CheckRequest, ToolContext
from earthgrep_agents.v2.tools.search import MAX_CHANGE_REGIONS, Was, accepted_examples, scope_regions, was_condition

log = get_logger("change_rank")
YES = (CheckLabel.sure_yes, CheckLabel.likely_yes)
RANKS = ("change", "thing")


def site_item(site: ChangeSite) -> CheckItem:
    """A deterministic place id per site, so both rankings share one check of the same site."""
    w, s, e, n = site.bbox
    geometry = {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}
    pid = uuid.uuid5(uuid.NAMESPACE_URL, f"earthgrep-e5:{site.site_id}")
    return CheckItem(place_id=pid, lon=site.lon, lat=site.lat, geometry=geometry)


async def round_requests(ctx: ToolContext, search: Search, scope: Scope, rnd: Round, top: int) -> list[ChangeRequest]:
    """The round's /v1/change request once per ranking (the `was` condition rebuilt from that search's examples)."""
    ch = rnd.change
    assert ch is not None
    assert rnd.year_from is not None
    conditions = []
    if ch.was:
        other = next(s for s in await ctx.store.list_searches(search.chat_id) if s.handle == ch.was)
        was = Was(other.handle, accepted_examples(await ctx.store.get_places(other.id)))
        cond, _, _ = await was_condition(ctx, scope, was, rnd.year_from)
        conditions.append(cond)
    sid = scope.search_scope_id
    regions = scope_regions(scope)[:1] if sid else scope_regions(scope, MAX_CHANGE_REGIONS)
    return [
        ChangeRequest(
            vector=[float(x) for x in rnd.direction[:64]],
            direction=ch.direction,
            layer_from=layer_name(rnd.resolution_m, rnd.year_from),
            layer_to=layer_name(rnd.resolution_m, rnd.year),
            line_from=ch.line_from,
            line_to=ch.line_to,
            scope_id=sid,
            regions=regions,
            k_sites=top,
            conditions=conditions,
            rank=rank,
        )
        for rank in RANKS
    ]


async def compare(chats: list[UUID], top: int) -> dict[str, Any]:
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
    rows: list[dict[str, Any]] = []
    try:
        for chat_id in chats:
            ctx = ToolContext(
                job_id=f"e5-{uuid.uuid4().hex[:8]}", user_id="e5", chat_id=chat_id, message_id=uuid.uuid4(),
                store=store, search=search_api, checker=checker, meter=meter, events=ListSink(), settings=s,
            )  # fmt: skip
            for search in await store.list_searches(chat_id):
                rounds = [r for r in await store.list_rounds(search.id) if r.change and r.type.value == "initial"]
                if not rounds or search.concept_card is None:
                    continue
                rnd = rounds[0]
                scope = await store.get_scope(rnd.scope_id)
                if scope is None or len(rnd.direction) != 64:
                    continue
                reqs = await round_requests(ctx, search, scope, rnd, top)
                resps = [await search_api.change(r) for r in reqs]
                ranks = [str(getattr(r.stats, "rank", "change")) for r in resps]
                if ranks[1] != "thing":
                    sys.exit("the search service ignored rank=thing: deploy the search box first")
                items = {site_item(site).place_id: site_item(site) for r in resps for site in r.sites}
                assert rnd.change is not None
                req = CheckRequest(
                    card=search.concept_card, items=list(items.values()), year=rnd.year, year_from=rnd.year_from,
                    direction=rnd.change.direction,
                )  # fmt: skip
                call = CallContext(user_id="e5", purpose=LlmPurpose.check, job_id=ctx.job_id, search_id=search.id)
                verdicts = {v.place_id: v for v in await checker.check(call, req)}
                lists = [[site_item(site).place_id for site in r.sites] for r in resps]
                row: dict[str, Any] = {
                    "chat": str(chat_id), "search": search.handle, "title": search.title,
                    "years": f"{rnd.year_from}->{rnd.year}", "direction": rnd.change.direction, "was": rnd.change.was,
                    "checked": len(items), "overlap": len(set(lists[0]) & set(lists[1])),
                }  # fmt: skip
                for name, ids in zip(RANKS, lists, strict=True):
                    labels = [verdicts[i].label for i in ids if i in verdicts]
                    row[name] = {
                        "sites": len(ids), "yes": sum(lab in YES for lab in labels),
                        "yes_top10": sum(verdicts[i].label in YES for i in ids[:10] if i in verdicts),
                        "unchecked": sum(lab is None for lab in labels),
                        "instead": [verdicts[i].instead for i in ids if i in verdicts and verdicts[i].instead][:10],
                    }  # fmt: skip
                rows.append(row)
                log.info("e5 round", extra=row)
    finally:
        await store.close()
    return {"top": top, "rounds": rows, "usd": round(sum(x.usd for x in ledger.rows), 4), "calls": len(ledger.rows)}


def table(out: dict[str, Any]) -> str:
    lines = [f"top {out['top']}: yes = sure or likely yes by Haiku on the before/after pair", ""]
    lines.append(f"{'search':<34} {'years':<11} {'change':>12} {'thing':>12} {'overlap':>8}")
    for r in out["rounds"]:
        c, t = r["change"], r["thing"]
        name = f"{r['search']} {r['title']}"[:34]
        lines.append(
            f"{name:<34} {r['years']:<11} {c['yes']:>3}/{c['sites']:<3} t10 {c['yes_top10']:>2}"
            f" {t['yes']:>3}/{t['sites']:<3} t10 {t['yes_top10']:>2} {r['overlap']:>8}"
        )
    tot = {k: sum(r[k]["yes"] for r in out["rounds"]) for k in RANKS}
    lines += ["", f"total yes: change {tot['change']}, thing {tot['thing']}; ${out['usd']} in {out['calls']} calls"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    p.add_argument("--chat", action="append", required=True, type=UUID, help="a chat id (repeatable)")
    p.add_argument("--top", type=int, default=20)
    p.add_argument("--out", default=None)
    a = p.parse_args(argv)
    with run() as run_id:
        out = asyncio.run(compare(a.chat, a.top)) | {"run_id": run_id}
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1, default=str)
    print(table(out))


if __name__ == "__main__":
    main()
