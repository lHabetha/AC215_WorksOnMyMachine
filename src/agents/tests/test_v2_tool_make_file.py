"""make_file: a PDF report, CSV and GeoJSON of a round, stored with the chat and announced by file events; the PDF
and CSV builders; G5 lets it through on an earlier search; the eval rules accept the files it wrote."""

import csv
import io
import json
from datetime import UTC, datetime

from earthgrep.agent_schemas import (
    CheckLabel,
    EventType,
    FileData,
    FileFormat,
    Label,
    LabelSource,
    Message,
    Search,
    SearchType,
    ShowFilter,
    Tier,
    ToolStatus,
    new_id,
)
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.evals.rules import claimed_files
from earthgrep_agents.v2.fakes import ListSink, make_context
from earthgrep_agents.v2.files import Report, file_name, latin1, to_csv, to_pdf
from earthgrep_agents.v2.gates import G5
from earthgrep_agents.v2.schemas import MakeFileIn, MakeFileOut, SearchIn
from earthgrep_agents.v2.tools.make_file import MakeFileTool
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search

CYCLE = [CheckLabel.sure_yes, CheckLabel.likely_yes, CheckLabel.unsure, CheckLabel.likely_no, CheckLabel.sure_no]


async def _searched() -> tuple[ToolContext, Search]:
    ctx = await make_context()
    s = await seed_search(ctx)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    await ctx.store.add_labels([
        Label(
            id=new_id(), search_id=s.id, place_id=r.place_id, label=CYCLE[(r.rank - 1) % 5],
            score=CYCLE[(r.rank - 1) % 5].score, source=LabelSource.haiku,
            reason="Fairways and greens \u2013 a golf course", lon=0, lat=0, created_at=datetime.now(UTC),
        )
        for r in await ctx.store.results_for_round(rnd.id)
    ])  # fmt: skip
    return ctx, s


async def _make(ctx: ToolContext, **kw: object) -> MakeFileOut:
    out = (await MakeFileTool().run(ctx, MakeFileIn.model_validate({"search_id": "s1", **kw}))).output
    assert isinstance(out, MakeFileOut)
    return out


async def test_refused_without_a_round() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    out = await _make(ctx)
    assert out.status is ToolStatus.refused
    assert "no round yet" in out.warnings[0]
    assert isinstance(ctx.events, ListSink)
    assert ctx.events.of(EventType.file) == []


async def test_writes_pdf_csv_geojson_with_the_chat() -> None:
    ctx, s = await _searched()
    out = await _make(ctx, formats=["pdf", "csv", "geojson"], summary="Golf courses, checked on images.")
    assert out.status is ToolStatus.ok
    assert [f.format for f in out.files] == [FileFormat.pdf, FileFormat.csv, FileFormat.geojson]
    assert {f.places for f in out.files} == {60}  # default filter: 100 results less the 20 likely_no and 20 sure_no
    assert out.files[0].name == "earthgrep-golf-courses-round-1.pdf"
    assert isinstance(ctx.events, ListSink)
    events = ctx.events.of(EventType.file)
    assert len(events) == 3
    pdf_ev = events[0]
    assert isinstance(pdf_ev, FileData)
    assert pdf_ev.url == f"/api/v1/chats/{ctx.chat_id}/files/{pdf_ev.file_id}"
    assert (pdf_ev.search_id, pdf_ev.round, pdf_ev.media_type) == (s.id, 1, "application/pdf")

    stored = await ctx.store.files_for_message(ctx.message_id)
    assert [f.format for f in stored] == ["pdf", "csv", "geojson"]
    got = await ctx.store.get_file(pdf_ev.file_id, ctx.user_id)
    assert got is not None
    assert got[1].startswith(b"%PDF")
    assert got[0].size == len(got[1])
    assert await ctx.store.get_file(pdf_ev.file_id, "someone-else") is None

    csv_file = await ctx.store.get_file(events[1].file_id, ctx.user_id)
    assert csv_file is not None
    rows = list(csv.DictReader(io.StringIO(csv_file[1].decode())))
    assert len(rows) == 60
    assert not {"likely_no", "sure_no"} & {r["tier"] for r in rows}
    assert rows[0]["google_maps"].startswith("https://www.google.com/maps/place/")
    geo_file = await ctx.store.get_file(events[2].file_id, ctx.user_id)
    assert geo_file is not None
    doc = json.loads(geo_file[1])
    assert doc["type"] == "FeatureCollection"
    assert len(doc["features"]) == 60
    assert "AlphaEarth" in doc["attribution"]


async def test_filter_all_and_sure() -> None:
    ctx, _ = await _searched()
    every = await _make(ctx, formats=["csv", "csv"], filter=ShowFilter.all)
    assert [f.places for f in every.files] == [100]  # a format asked twice is written once
    assert (await _make(ctx, formats=["csv"], filter=ShowFilter.sure)).files[0].places == 40


async def test_g5_lets_make_file_through_on_an_earlier_search() -> None:
    ctx, s = await _searched()
    msg = Message(id=ctx.message_id, chat_id=ctx.chat_id, role="agent", job_id=ctx.job_id,
                  created_at=datetime.now(UTC))  # fmt: skip
    await ctx.store.add_message(msg)  # a later message: s1 is now an earlier search
    assert await G5()(ctx, "show", MakeFileIn(search_id="s1")) is not None
    assert await G5()(ctx, "make_file", MakeFileIn(search_id="s1")) is None
    assert s.handle == "s1"


def _report(**kw: object) -> Report:
    rows = [
        {"ref": "r1.1", "rank": 1, "tier": "sure_yes", "check_score": 1.0, "search_score": 0.9, "reason": "Greens",
         "lon": -71.1, "lat": 42.3, "region": "US-MA", "area_m2": 450_000.0},
        {"ref": "r1.2", "rank": 2, "tier": "unsure", "check_score": 0.0, "search_score": 0.8, "reason": None,
         "lon": -71.2, "lat": 42.4, "region": "US-MA", "area_m2": None},
    ]  # fmt: skip
    base = dict(
        title="Golf courses", scope_line="Middlesex County, MA · 2025 · 40 m", round=1, type="initial",
        made_at=datetime(2026, 11, 3, 4, 20, tzinfo=UTC), rows=rows, total=3,
        counts={Tier.sure_yes: 1, Tier.unsure: 1, Tier.sure_no: 1}, summary="Two golf courses — one unsure.",
    )  # fmt: skip
    return Report(**(base | kw))


def test_pdf_has_summary_counts_table_links_and_attribution() -> None:
    pdf = to_pdf(_report(), compress=False)
    assert pdf.startswith(b"%PDF")
    for want in [b"Golf courses", b"Middlesex County, MA", b"Two golf courses - one unsure.", b"Counts by tier",
                 b"Sure not", b"r1.2", b"42.30000, -71.10000", b"45.0", b"AlphaEarth",
                 b"https://www.google.com/maps/place/42.30000,-71.10000"]:  # fmt: skip
        assert want in pdf, want
    assert to_pdf(_report()) == to_pdf(_report())  # same data, same bytes (creation date = made_at)


def test_text_folding_and_names() -> None:
    assert (
        latin1("\u0141\u00f3d\u017a \u2013 \u201cC\u00f3rdoba\u201d \u2026 \u2265 3")
        == 'L\u00f3dz - "C\u00f3rdoba" ... >= 3'
    )
    assert latin1("\u6771\u4eac") == "??"
    assert (
        file_name("Golf courses in \u0141\u00f3d\u017a!", 2, FileFormat.csv)
        == "earthgrep-golf-courses-in-lodz-round-2.csv"
    )
    assert file_name("\u6771\u4eac", 1, FileFormat.pdf) == "earthgrep-search-round-1.pdf"
    rows = list(csv.DictReader(io.StringIO(to_csv(_report().rows).decode())))
    assert rows[1]["area_m2"] == ""
    assert rows[1]["google_maps"].endswith("/data=!3m1!1e3")


def test_rules_accept_only_files_make_file_wrote() -> None:
    made = ["earthgrep-golf-courses-round-1.pdf"]
    assert claimed_files("I made the PDF report: earthgrep-golf-courses-round-1.pdf is under this answer.", made) == []
    assert claimed_files("I also saved golf.xlsx.", made) == ["golf.xlsx"]
    assert claimed_files("I wrote the PDF report on the findings.") != []
