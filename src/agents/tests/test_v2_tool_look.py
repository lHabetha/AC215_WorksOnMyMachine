"""look on fakes: images back to the agent as tool_result blocks, the per-message image cap, the agent's own labels
(relabel) over Haiku's in check, show and find_feedback, and G5. The loop sending the images: test_v2_loop.py."""

import base64
from datetime import timedelta

from earthgrep.agent_schemas import (
    CheckBias,
    CheckLabel,
    EventType,
    LabelSource,
    Message,
    Place,
    PlaceOrigin,
    SearchType,
    Tier,
    ToolStatus,
    new_id,
)
from earthgrep.chats import latest_labels, utcnow
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.fakes import FakeChecker, FakeChipSource, FakeMeter, make_context
from earthgrep_agents.v2.gates import run_gates
from earthgrep_agents.v2.schemas import CheckIn, FindFeedbackIn, LookIn, SearchIn, ShowIn
from earthgrep_agents.v2.tools.check import CheckTool
from earthgrep_agents.v2.tools.find_feedback import FindFeedbackTool
from earthgrep_agents.v2.tools.look import LookTool, look_width
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.show import ShowTool
from earthgrep_agents.v2.tools.testing import seed_search


async def _checked(**settings):
    ctx = await make_context(settings=AgentSettings(_env_file=None, **settings))
    s = await seed_search(ctx)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    await CheckTool().run(ctx, CheckIn(search_id="s1"))
    return ctx, s


async def _ref_with(ctx, s, labels: tuple[CheckLabel, ...]) -> tuple[str, Place]:
    """The first result of round 1 whose label is one of `labels`, as (ref, place)."""
    rnd = (await ctx.store.list_rounds(s.id))[0]
    latest = latest_labels(await ctx.store.labels_for_search(s.id))
    places = {p.id: p for p in await ctx.store.get_places(s.id)}
    r = next(r for r in await ctx.store.results_for_round(rnd.id) if latest[r.place_id].label in labels)
    return f"r1.{r.rank}", places[r.place_id]


async def test_look_sends_images_with_source_and_sharpness():
    ctx, _ = await _checked()
    res = await LookTool().run(ctx, LookIn(search_id="s1", places=["r1.3", "e2"]))
    out = res.output
    assert out.status is ToolStatus.ok
    assert [lk.ref for lk in out.looked] == ["r1.3", "e2"]
    assert [lk.image for lk in out.looked] == [1, 2]
    lk = out.looked[0]
    assert lk.source == "fake"
    assert (lk.m_per_px or 0) > 0
    assert 200 <= (lk.size_m or 0) <= 4000
    assert lk.captured == "2023-07"
    assert lk.tier is not Tier.unchecked  # the check's label comes along
    assert lk.label_by == "haiku"
    assert [b["type"] for b in res.blocks] == ["text", "image", "text", "image"]
    assert res.blocks[0]["text"].startswith("Image 1: r1.3 · fake · ")
    img = res.blocks[1]["source"]
    assert img["media_type"] == "image/jpeg"
    assert base64.b64decode(img["data"])[:3] == b"\xff\xd8\xff"
    assert out.images_left == 18
    assert ctx.look_images == 2
    assert len(ctx.seen) == 2
    assert "data" not in res.output.model_dump_json()  # images never reach agent_steps
    assert "r1.3" in res.summary


async def test_relabel_needs_a_look_in_this_message():
    ctx, s = await _checked()
    ref, _ = await _ref_with(ctx, s, (CheckLabel.likely_no, CheckLabel.sure_no))
    before = len(await ctx.store.labels_for_search(s.id))
    res = await LookTool().run(
        ctx, LookIn(search_id="s1", relabel=[{"ref": ref, "label": "sure_yes", "reason": "panels"}])
    )
    assert res.output.status is ToolStatus.refused
    assert ref in res.output.warnings[0]
    assert len(await ctx.store.labels_for_search(s.id)) == before


async def test_relabel_overrides_haiku_for_check_show_and_the_record():
    ctx, s = await _checked()
    ref, p = await _ref_with(ctx, s, (CheckLabel.sure_no,))
    tool = LookTool()
    await tool.run(ctx, LookIn(search_id="s1", places=[ref]))
    res = await tool.run(
        ctx, LookIn(search_id="s1", relabel=[{"ref": ref, "label": "sure_yes", "reason": "rows of solar panels"}])
    )
    out = res.output
    assert out.status is ToolStatus.ok
    assert [(r.ref, r.was, r.now, r.was_by) for r in out.relabelled] == [(ref, Tier.sure_no, CheckLabel.sure_yes,
                                                                          "haiku")]  # fmt: skip
    assert "overrode the image check" in out.next
    lab = latest_labels(await ctx.store.labels_for_search(s.id))[p.id]
    assert (lab.source, lab.label, lab.bias) == (LabelSource.agent, CheckLabel.sure_yes, CheckBias.none)
    assert lab.reason.startswith("Agent looked (fake, ")
    assert lab.reason.endswith("rows of solar panels")
    assert lab.chip_id == ctx.seen[p.id].chip_id
    rnd = (await ctx.store.list_rounds(s.id))[0]
    assert lab.round_id == rnd.id
    ev = ctx.events.of(EventType.check_result)[-1]
    assert (ev.place_id, ev.label, ev.chip_id) == (p.id, CheckLabel.sure_yes, lab.chip_id)
    item = next(it for it in ctx.events.of(EventType.round)[-1].results if it.place_id == p.id)
    assert item.tier is Tier.sure_yes

    again = (await CheckTool().run(ctx, CheckIn(search_id="s1", bias=CheckBias.strict, recheck=True))).output
    assert again.kept_labels >= 1  # a later check keeps the agent's label ...
    assert latest_labels(await ctx.store.labels_for_search(s.id))[p.id].source is LabelSource.agent  # ... it counts
    await ShowTool().run(ctx, ShowIn(search_id="s1"))
    assert p.id in ctx.events.of(EventType.show)[-1].place_ids  # Haiku's sure_no would hide it
    record = (await FindFeedbackTool().run(ctx, FindFeedbackIn(search_id="s1"))).output.record
    assert "set by the agent after looking" in record
    assert f"- {ref} " in record
    assert "(agent's look)" in record


async def test_relabelled_example_is_accepted():
    ctx, s = await _checked()
    rejected = [p for p in await ctx.store.get_places(s.id) if p.origin is PlaceOrigin.example and not p.accepted]
    assert len(rejected) == 1  # seed_search: e9 is a rejected example
    tool = LookTool()
    await tool.run(ctx, LookIn(search_id="s1", places=["e9"]))
    await tool.run(ctx, LookIn(search_id="s1", relabel=[{"ref": "e9", "label": "likely_yes", "reason": "greens"}]))
    assert (await ctx.store.get_places(s.id, [rejected[0].id]))[0].accepted is True


async def test_images_per_message_are_capped():
    ctx, _ = await _checked(AGENT_LOOK_MAX_IMAGES=3)
    tool = LookTool()
    out = (await tool.run(ctx, LookIn(search_id="s1", places=["r1.1", "r1.2", "r1.3", "r1.4"]))).output
    assert [lk.image for lk in out.looked] == [1, 2, 3, None]
    assert out.looked[3].error == "no look images left in this message"
    assert "r1.4 not shown" in out.warnings[0]
    assert out.images_left == 0
    res = await tool.run(ctx, LookIn(search_id="s1", places=["r1.5"]))
    assert res.output.status is ToolStatus.error
    assert res.blocks == []
    ctx2, _ = await _checked(AGENT_MAX_IMAGES=1)  # the job-wide image cap binds too
    assert (await tool.run(ctx2, LookIn(search_id="s1", places=["r1.1", "r1.2"]))).output.images_left == 0


async def test_no_image_and_unknown_refs_are_errors():
    ctx, _ = await _checked()
    ctx.images = FakeChecker(fail_every=1)  # no imagery anywhere
    out = (await LookTool().run(ctx, LookIn(search_id="s1", places=["r1.1"]))).output
    assert out.status is ToolStatus.error
    assert out.looked[0].error == "no image here (fake)"
    assert not ctx.seen
    out = (await LookTool().run(ctx, LookIn(search_id="s1", places=["r9.1", "e99"]))).output
    assert out.status is ToolStatus.error
    assert "r9.1" in out.warnings[0]
    assert "e99" in out.warnings[0]
    ctx.images = None
    out = (await LookTool().run(ctx, LookIn(search_id="s1", places=["r1.1"]))).output
    assert out.looked[0].error == "images are not available on this server"


def test_look_width_follows_the_place_not_the_concept():
    def p(geometry=None, area=None):
        return Place(id=new_id(), search_id=new_id(), origin=PlaceOrigin.result, source="search", lon=-114.5,
                     lat=32.66, geometry=geometry, area_m2=area, created_at=utcnow())  # fmt: skip

    box = {"type": "Polygon", "coordinates": [[[-114.5, 32.66], [-114.499, 32.66], [-114.499, 32.661],
                                               [-114.5, 32.661], [-114.5, 32.66]]]}  # fmt: skip
    assert look_width(p(box), None) == 300.0  # ~110 m across: at least 300 m
    big = {"type": "Polygon", "coordinates": [[[-114.5, 32.66], [-114.49, 32.66], [-114.49, 32.67], [-114.5, 32.66]]]}
    assert 1700 < look_width(p(big), None) < 1800  # ~1.1 km x 1.6
    assert look_width(p(area=40_000), None) == 320.0  # 200 m square x 1.6
    assert look_width(p(), None) == 600.0
    assert look_width(p(big), 250) == 250.0
    assert look_width(p(), 5000) == 4000.0


async def test_look_is_not_gated_by_g5_on_an_earlier_search():
    ctx, _ = await _checked()
    later = utcnow() + timedelta(seconds=1)
    ctx.message_id = new_id()
    await ctx.store.add_message(Message(id=ctx.message_id, chat_id=ctx.chat_id, role="agent", created_at=later))
    refusal, _ = await run_gates(ctx, "check", CheckIn(search_id="s1"))
    assert refusal is not None  # a follow-up check still needs find_feedback
    assert refusal.gate.value == "G5"
    refusal, _ = await run_gates(ctx, "look", LookIn(search_id="s1", places=["r1.78"]))
    assert refusal is None


async def test_haiku_checker_chip_uses_the_check_pipeline():
    from earthgrep_agents.v2.api import CheckItem
    from earthgrep_agents.v2.checker import HaikuChecker

    stored = []

    async def keep(cid, data):
        stored.append(cid)

    s = AgentSettings(_env_file=None)
    checker = HaikuChecker(FakeMeter(), FakeChipSource(), s, chip_store=keep)
    item = CheckItem(place_id=new_id(), lon=-114.5269, lat=32.65966)
    chip = await checker.chip(item, 960.0, s.chip_px_wide)
    assert chip["source"] == "fake"
    assert chip["px"] == s.chip_px_wide  # a sharp source keeps its pixels
    assert stored == [chip["chip_id"]]  # the app can show what the agent saw

    class Sentinel2(FakeChipSource):
        async def outlined_chip(self, lon, lat, geometry, size_m, px, year=None):
            return await super().outlined_chip(lon, lat, geometry, size_m, px, year) | {"native_gsd_m": 10.0}

    checker = HaikuChecker(FakeMeter(), Sentinel2(), s)
    chip = await checker.chip(item, 1500.0, s.chip_px_wide)
    assert chip["px"] == s.chip_px  # Sentinel-2 comes back at chip_px: no detail in the extra pixels
