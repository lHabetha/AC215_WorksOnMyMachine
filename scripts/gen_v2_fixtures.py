"""Write the v2 frontend fixtures (contract P06): finished jobs whose events use the v2 types, every payload validated
against earthgrep.agent_schemas. Deterministic; rerun after a contract change:

    uv run python scripts/gen_v2_fixtures.py      # -> src/frontend/src/mocks/fixtures/v2/*.json

The `report` job (make_file) also writes the two files it announces, made by the real builders
(earthgrep_agents.v2.files), to fixtures/v2/files/; the mock backend serves them as GET /chats/{id}/files/{id}.
"""

import json
import random
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from earthgrep import agent_schemas as a

OUT = Path(__file__).resolve().parent.parent / "src/frontend/src/mocks/fixtures/v2"
T0 = datetime(2026, 10, 29, 18, 0, tzinfo=UTC)
MA = (-73.5, 41.24, -69.93, 42.89)  # Massachusetts bbox
TIER_WEIGHTS = [0.3, 0.2, 0.15, 0.2, 0.15]  # sure_yes .. sure_no


class Job:
    def __init__(self, name: str, text: str, chat: uuid.UUID | None = None) -> None:
        self.rng = random.Random(name)
        self.name, self.text = name, text
        self.chat = chat or self.uid()
        self.events: list[dict[str, Any]] = []
        self.t = T0
        self.usd = 0.0
        self.step = 0

    def uid(self) -> uuid.UUID:
        return uuid.UUID(int=self.rng.getrandbits(128), version=4)

    def emit(self, type: str, data: Any, dt: float = 0.4) -> None:
        self.t += timedelta(seconds=dt)
        if isinstance(data, a.EventData):
            a.EVENT_DATA[a.EventType(type)].model_validate(data.model_dump())  # the right payload for the type
            data = data.model_dump(mode="json", exclude_none=True)
        self.events.append(
            {"seq": len(self.events) + 1, "type": type, "at": self.t.strftime("%Y-%m-%dT%H:%M:%SZ"), "data": data}
        )

    def status(self, phase: str, detail: str | None = None) -> None:
        self.emit("status", {"phase": phase, "detail": detail})

    def think(self, text: str) -> None:
        block = sum(e["type"] == "thinking" and e["data"]["delta"].endswith("\n") for e in self.events)
        words = text.split(" ")
        for i in range(0, len(words), 4):
            chunk = " ".join(words[i : i + 4]) + (" " if i + 4 < len(words) else "\n")
            self.emit("thinking", a.ThinkingDelta(block=block, delta=chunk), dt=0.15)

    def tool(self, tool: str, inp: dict, status: a.ToolStatus, summary: str, nxt: str, ms: int) -> uuid.UUID:
        self.step += 1
        call, step = f"toolu_{self.name}_{self.step:02d}", self.uid()
        self.emit("tool_start", a.ToolStart(call_id=call, step_id=step, tool=tool, input=inp))
        self._pending = (call, step, tool, status, summary, nxt, ms)
        return step

    def end(self) -> None:
        call, step, tool, status, summary, nxt, ms = self._pending
        self.emit(
            "tool_end",
            a.ToolEnd(call_id=call, step_id=step, tool=tool, status=status, summary=summary, next=nxt, ms=ms),
            dt=ms / 1000,
        )

    def cost(self, usd: float) -> None:
        self.usd = round(self.usd + usd, 4)
        self.emit("cost", a.CostData(message_usd=self.usd))

    def job(self, status: str = "done") -> dict[str, Any]:
        return {
            "job_id": uuid.UUID(int=self.rng.getrandbits(128)).hex,
            "conversation_id": str(self.chat),
            "client_msg_id": str(self.uid()),
            "text": self.text,
            "status": status,
            "created_at": T0.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "updated_at": self.t.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "last_seq": len(self.events),
            "cost_usd": self.usd,
            "events": self.events,
        }


def ma_polygon() -> dict[str, Any]:
    w, s, e, n = MA
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def search_record(j: Job, sid: uuid.UUID, title: str, rounds: int, shown: int) -> a.SearchSummary:
    s = a.Search(
        id=sid, chat_id=j.chat, handle="s1", title=title, resolution_m=a.Resolution.m40, rounds=rounds, shown=shown,
        created_at=T0, updated_at=j.t,
    )  # fmt: skip
    return a.SearchSummary(id=sid, handle="s1", title=title, line=a.search_line(s, "MA"))


def places(j: Job, sid: uuid.UUID, n: int, bbox: tuple[float, ...] = MA) -> list[a.Place]:
    w, s, e, nn = bbox
    out = []
    for _ in range(n):
        lon, lat = round(j.rng.uniform(w, e), 5), round(j.rng.uniform(s, nn), 5)
        d = 0.004
        geom = {
            "type": "Polygon",
            "coordinates": [
                [[lon - d, lat - d], [lon + d, lat - d], [lon + d, lat + d], [lon - d, lat + d], [lon - d, lat - d]]
            ],
        }
        out.append(
            a.Place(
                id=j.uid(),
                search_id=sid,
                origin=a.PlaceOrigin.result,
                source="search",
                lon=lon,
                lat=lat,
                geometry=geom,
                area_m2=round(j.rng.uniform(2e5, 9e5)),
                region="US-MA",
                created_at=T0,
            )
        )
    return out


def label_of(j: Job) -> a.CheckLabel:
    return j.rng.choices(list(a.CheckLabel), TIER_WEIGHTS)[0]


def check_all(
    j: Job, sid: uuid.UUID, rid: uuid.UUID | None, ps: list[a.Place], labels: dict[uuid.UUID, a.CheckLabel]
) -> None:
    for p in ps:
        lab = labels.setdefault(p.id, label_of(j))
        chip = f"chip{p.id.hex[:12]}"
        reason = {
            "sure_yes": "Fairways, greens and bunkers are clear.",
            "sure_no": "A park with ball fields, no greens.",
        }
        j.emit(
            "check_result",
            a.CheckResultData(
                search_id=sid,
                place_id=p.id,
                round_id=rid,
                label=lab,
                score=lab.score,
                reason=reason.get(lab.value, "One feature is hard to see at this sharpness."),
                chip_id=chip,
                chip_url=f"/api/v1/chips/{chip}",
                seen=a.Seen.clear,
            ),
            dt=0.08,
        )


def round_event(
    j: Job,
    sid: uuid.UUID,
    rid: uuid.UUID,
    n: int,
    type: a.SearchType,
    ps: list[a.Place],
    labels: dict,
    changed: str | None = None,
) -> None:
    items = []
    for rank, p in enumerate(ps, 1):
        lab = labels.get(p.id)
        items.append(
            a.ResultItem(
                place_id=p.id,
                rank=rank,
                score=round(0.93 - rank * 0.0012, 4),
                tier=a.tier_of(lab),
                check_score=lab.score if lab else None,
                lon=p.lon,
                lat=p.lat,
                geometry=p.geometry,
                area_m2=p.area_m2,
                region=p.region,
                chip_id=f"chip{p.id.hex[:12]}" if lab else None,
            )
        )
    counts = {t: sum(i.tier == t for i in items) for t in a.Tier}
    j.emit(
        "round",
        a.RoundData(
            search_id=sid,
            round_id=rid,
            n=n,
            type=type,
            resolution_m=a.Resolution.m40,
            results=items,
            tier_counts={k: v for k, v in counts.items() if v},
            changed=changed,
        ),
    )


def show(
    j: Job, sid: uuid.UUID, rid: uuid.UUID, ps: list[a.Place], labels: dict, flt: a.ShowFilter = a.ShowFilter.default
) -> int:
    keep = [p for p in ps if a.tier_of(labels.get(p.id)) in a.SHOW_TIERS[flt]]
    keep.sort(key=lambda p: a.TIER_ORDER.index(a.tier_of(labels.get(p.id))))
    shown = keep[: a.MAX_SHOWN]
    note = f"{len(shown)} of {len(keep)} shown; the export has all" if len(keep) > a.MAX_SHOWN else None
    j.emit(
        "show",
        a.ShowData(
            search_id=sid,
            round_id=rid,
            filter=flt,
            place_ids=[p.id for p in shown],
            total=len(ps),
            note=note,
            scope_line="Massachusetts · 2025 · 40 m",
        ),
    )
    return len(shown)


def golf(name: str = "golf-ma", potential: int = 100, refine: bool = True) -> dict[str, Any]:
    text = "golf courses in Massachusetts" + (" — show me 500" if potential == 500 else "")
    j = Job(name, text)
    sid = j.uid()
    j.status("queued")
    j.status("running")
    j.think(
        "The user wants golf courses in Massachusetts. That is a whole state, so no polygon is needed. "
        "Golf courses are large and distinct at 40 m."
    )
    card = a.ConceptCard(
        label="Golf course",
        features=["fairways", "greens", "sand bunkers"],
        look_alikes=["park", "cemetery", "sod farm"],
        typical_size_m=600,
    )
    j.tool(
        "set_scope",
        {
            "search_id": "new",
            "title": "Golf courses",
            "regions": ["Massachusetts"],
            "resolution_m": 40,
            "potential_results": potential,
            "concept_card": card.model_dump(exclude_none=True),
        },
        a.ToolStatus.ok,
        "Massachusetts · 2025 · 40 m: 13.0 M cells, search possible",
        "Find examples: OSM leisure=golf_course is the best source.",
        900,
    )
    j.emit(
        "searches",
        a.SearchesData(active_search_id=sid, searches=[search_record(j, sid, "Golf courses", 0, 0)], opened=sid),
    )
    scope = a.Scope(
        id=j.uid(),
        search_id=sid,
        kind="regions",
        label="Massachusetts",
        regions=["US-MA"],
        polygon=ma_polygon(),
        resolution_m=a.Resolution.m40,
        cells=13_000_000,
        scan_cells=6_000_000,
        coverage=1.0,
        area_km2=21_000,
        expected_results=60,
        potential_results=potential,
        search_possible=True,
        created_at=j.t,
    )
    j.emit("scope", a.ScopeData(search_id=sid, scope=scope))
    j.end()
    j.cost(0.02)
    j.tool(
        "find_examples",
        {"search_id": "s1", "source": "osm", "osm_tags": ["leisure=golf_course"], "limit": 15},
        a.ToolStatus.ready,
        "15 OSM golf courses, 12 accepted in 6 areas",
        "Search now; the check on the results is the real test.",
        7000,
    )
    ex = places(j, sid, 15)
    ex = [
        p.model_copy(
            update={
                "origin": a.PlaceOrigin.example,
                "source": a.ExampleSource.osm,
                "name": f"Example Golf Club {i + 1}",
                "ref": f"way/{100000 + i}",
                "accepted": i < 12,
            }
        )
        for i, p in enumerate(ex)
    ]
    labels: dict[uuid.UUID, a.CheckLabel] = {
        p.id: (a.CheckLabel.sure_yes if p.accepted else a.CheckLabel.likely_no) for p in ex
    }
    check_all(j, sid, None, ex, labels)
    j.emit("examples", a.ExamplesData(search_id=sid, examples=ex, accepted=12, areas=6))
    j.end()
    j.cost(0.03)
    j.status("running", "searching")
    rid = j.uid()
    j.tool(
        "search",
        {"search_id": "s1", "type": "initial"},
        a.ToolStatus.ok,
        f"Round 1 (initial): {potential} places, 6.0 M of 13.0 M cells in 0.5 s",
        "Check every result.",
        600,
    )
    ps = places(j, sid, potential)
    round_event(j, sid, rid, 1, a.SearchType.initial, ps, {})
    j.end()
    j.tool("check", {"search_id": "s1", "target": "results"}, a.ToolStatus.ok, "", "", 0)
    check_all(j, sid, rid, ps, labels)
    found = sum(labels[p.id].score > 0 for p in ps)
    j._pending = (
        *j._pending[:4],
        f"{potential} checked: {found} found, 60 expected · ranking",
        "Refine: yes at the top falls off early.",
        38_000,
    )
    j.end()
    j.cost(0.04 if potential == 100 else 0.12)
    round_event(j, sid, rid, 1, a.SearchType.initial, ps, labels)
    final_round, final_ps, changed = rid, ps, None
    if refine:
        j.think("Yes at the top, then it falls off. A refine round should help.")
        rid2 = j.uid()
        changed = "Changed since round 1: logistic regression on 100 checked places and 12 examples"
        j.tool(
            "search",
            {"search_id": "s1", "type": "refine"},
            a.ToolStatus.ok,
            "Round 2 (refine): 100 places, 70 already checked",
            "Check the 30 new places.",
            2400,
        )
        ps2 = ps[:70] + places(j, sid, 30)
        j.rng.shuffle(ps2)
        round_event(j, sid, rid2, 2, a.SearchType.refine, ps2, labels, changed)
        j.end()
        j.tool(
            "check",
            {"search_id": "s1", "target": "results"},
            a.ToolStatus.ok,
            "30 new checked, 70 kept · on target",
            "Show the results.",
            11_000,
        )
        check_all(j, sid, rid2, [p for p in ps2 if p.id not in labels], labels)
        j.end()
        j.cost(0.03)
        round_event(j, sid, rid2, 2, a.SearchType.refine, ps2, labels, changed)
        final_round, final_ps = rid2, ps2
    j.tool("show", {"search_id": "s1"}, a.ToolStatus.ok, "", "", 0)
    n = show(j, sid, final_round, final_ps, labels)
    j._pending = (*j._pending[:4], f"{n} shown (sure no hidden)", "Write the final message.", 50)
    j.end()
    j.emit(
        "searches",
        a.SearchesData(active_search_id=sid, searches=[search_record(j, sid, "Golf courses", 2 if refine else 1, n)]),
    )
    j.cost(0.02)
    msg = f"I found **{sum(labels[p.id].score > 0 for p in final_ps)} golf courses** in Massachusetts (2025, 40 m)."
    if changed:
        msg += " I refined the search once: " + changed[0].lower() + changed[1:] + "."
    j.emit(
        "final",
        a.FinalData(
            kind=a.FinalKind.results,
            text=msg,
            search_id=sid,
            scope_line="Massachusetts · 2025 · 40 m",
            changed=changed,
            new_search=True,
            cost_usd=j.usd,
            elapsed_s=(j.t - T0).total_seconds(),
        ),
    )
    j.status("done")
    return j.job()


def cant_answer() -> dict[str, Any]:
    j = Job("cant-answer", "solar farms in Kenya")
    j.status("queued")
    j.status("running")
    j.think("Kenya is not one of the 43 countries the index covers.")
    j.tool(
        "set_scope",
        {"search_id": "new", "title": "Solar farms", "regions": ["Kenya"], "resolution_m": 40},
        a.ToolStatus.not_possible,
        "Kenya is outside the searchable area",
        "Tell the user now, with what is covered.",
        300,
    )
    j.end()
    j.cost(0.01)
    j.emit(
        "final",
        a.FinalData(
            kind=a.FinalKind.cant_answer,
            reason_code=a.CantAnswerReason.outside_coverage,
            text="Kenya is not in my searchable range yet: I can search 43 countries, and Kenya is not one of them.",
            cost_usd=j.usd,
        ),
    )
    j.status("done")
    return j.job()


def question() -> dict[str, Any]:
    j = Job("question", "golf courses in Georgia")
    j.status("queued")
    j.status("running")
    j.tool(
        "set_scope",
        {"search_id": "new", "title": "Golf courses", "regions": ["Georgia"], "resolution_m": 40},
        a.ToolStatus.ambiguous_place,
        "Georgia: the US state or the country?",
        "Ask the user which Georgia.",
        200,
    )
    j.end()
    j.cost(0.01)
    j.emit(
        "final",
        a.FinalData(
            kind=a.FinalKind.question,
            text="Do you mean **Georgia, the US state**, or **Georgia, the country**?",
            cost_usd=j.usd,
        ),
    )
    j.status("done")
    return j.job()


def refined_followup() -> dict[str, Any]:
    """A second message on s1: find_feedback twice, then a refine round."""
    j = Job("refined", "half of these are just parks")
    sid = j.uid()
    j.status("queued")
    j.status("running")
    j.tool(
        "find_feedback",
        {"search_id": "s1"},
        a.ToolStatus.ok,
        "Record of s1: 1 round, 100 results, 41 found",
        "Write the diagnosis.",
        120,
    )
    j.end()
    diag = {
        "wants": "Golf courses without parks",
        "complaint": "wrong_things",
        "caused_by": "check",
        "evidence": "18 of 45 yes are parks",
        "change": "Re-check excluding parks, then refine",
    }
    j.tool(
        "find_feedback",
        {"search_id": "s1", "diagnosis": diag},
        a.ToolStatus.ok,
        "Diagnosis accepted: redo from check",
        "Check again with bias exclude=['park'].",
        80,
    )
    j.end()
    labels: dict[uuid.UUID, a.CheckLabel] = {}
    ps = places(j, sid, 100)
    rid = j.uid()
    changed = "Changed since round 1: check excludes parks; logistic regression on 100 labels"
    j.tool(
        "search",
        {"search_id": "s1", "type": "refine"},
        a.ToolStatus.ok,
        "Round 2 (refine): 100 places",
        "Check the new places.",
        2500,
    )
    round_event(j, sid, rid, 2, a.SearchType.refine, ps, labels, changed)
    j.end()
    check_all(j, sid, rid, ps, labels)
    round_event(j, sid, rid, 2, a.SearchType.refine, ps, labels, changed)
    j.cost(0.05)
    show(j, sid, rid, ps, labels)
    j.emit(
        "final",
        a.FinalData(
            kind=a.FinalKind.results,
            text="I re-checked without parks and refined the search.",
            search_id=sid,
            scope_line="Massachusetts · 2025 · 40 m",
            changed=changed,
            cost_usd=j.usd,
        ),
    )
    j.status("done")
    return j.job()


def report_followup() -> dict[str, Any]:
    """A follow-up on s1 asking for a report: make_file writes a PDF and a CSV (two file events), then one line."""
    from earthgrep_agents.v2.files import Report, build, file_name

    j = Job("report", "write a PDF report on the initial findings")
    sid = j.uid()
    ps = places(j, sid, 100)
    labels = {p.id: label_of(j) for p in ps}
    rows = [
        {"search": "s1", "round": 1, "type": "initial", "rank": rank, "ref": f"r1.{rank}",
         "tier": a.tier_of(labels[p.id]).value, "check_score": labels[p.id].score,
         "search_score": round(0.93 - rank * 0.0012, 4), "reason": "Fairways, greens and bunkers are clear."
         if labels[p.id] is a.CheckLabel.sure_yes else "One feature is hard to see at this sharpness.",
         "instead": None, "lon": p.lon, "lat": p.lat, "region": p.region, "area_m2": p.area_m2, "resolution_m": 40,
         "year": a.YEAR, "scope": "Massachusetts"}
        for rank, p in enumerate(ps, 1)
    ]  # fmt: skip
    keep = [r for r in rows if a.Tier(r["tier"]) in a.SHOW_TIERS[a.ShowFilter.default]]
    rep = Report(
        title="Golf courses", scope_line="Massachusetts · 2025 · 40 m", round=1, type="initial", made_at=j.t,
        rows=keep, total=len(rows), counts={t: sum(r["tier"] == t for r in rows) for t in a.Tier},
        summary="Golf courses in Massachusetts found by satellite similarity to 12 OpenStreetMap examples, each "
        "checked on an aerial image. Parks and sports fields were the main look-alikes; most of them are marked "
        "probably not or sure not.",
    )  # fmt: skip
    j.status("queued")
    j.status("running")
    j.think("The user wants a report of the first round. make_file writes a PDF and a CSV.")
    inp = {"search_id": "s1", "formats": ["pdf", "csv"], "summary": rep.summary}
    made = []
    j.tool("make_file", inp, a.ToolStatus.ok, "", "The files are download cards under your answer.", 900)
    for fmt in (a.FileFormat.pdf, a.FileFormat.csv):
        content = build(fmt, rep)
        f = a.ChatFile(
            id=j.uid(), chat_id=j.chat, message_id=j.uid(), search_id=sid, job_id="report", user_id="u-demo",
            format=fmt, name=file_name(rep.title, 1, fmt), media_type=a.FILE_MEDIA_TYPES[fmt], size=len(content),
            round=1, places=len(keep), created_at=j.t,
        )  # fmt: skip
        (OUT / "files").mkdir(exist_ok=True)
        (OUT / "files" / f.name).write_bytes(content)
        j.emit("file", a.FileData.of(f))
        made.append(f)
    j._pending = (*j._pending[:4], "s1 round 1: " + ", ".join(f"{f.name} ({f.places} places)" for f in made),
                  *j._pending[5:])  # fmt: skip
    j.end()
    j.cost(0.03)
    text = f"The PDF report and a CSV of the {len(keep)} places are under this answer."
    j.emit("final", a.FinalData(kind=a.FinalKind.reply, text=text, search_id=sid, cost_usd=j.usd))
    j.status("done")
    return j.job()


def waldo() -> dict[str, Any]:
    """The "find Waldo" easter egg (earthgrep_agents.v2.easter_eggs): no steps, one final the frontend plays."""
    from earthgrep_agents.v2.easter_eggs import WALDO, WALDO_TEXT

    j = Job("waldo", "find waldo")
    j.status("queued")
    j.status("running")
    j.usd = 0.001
    j.emit("final", a.FinalData(kind=a.FinalKind.reply, text=WALDO_TEXT, easter_egg=WALDO, cost_usd=j.usd))
    j.status("done")
    return j.job()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fixtures = {
        "golf-ma": golf(),
        "cant-answer": cant_answer(),
        "question": question(),
        "refined": refined_followup(),
        "places-500": golf("places-500", potential=500, refine=False),
        "report": report_followup(),
        "waldo": waldo(),
    }
    for name, job in fixtures.items():
        head = json.dumps({k: v for k, v in job.items() if k != "events"}, ensure_ascii=False)[:-1]
        lines = ",\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in job["events"])
        (OUT / f"{name}.json").write_text(f'{head}, "events": [\n{lines}\n]}}\n')  # one event per line
        print(f"{name}: {len(job['events'])} events")


if __name__ == "__main__":
    main()
