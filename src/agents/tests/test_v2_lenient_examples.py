"""Lenient examples (Linus, 30 Oct): trusted-source examples Haiku calls unsure on Sentinel-2 count as likely_yes and
seed the search; unsure examples are always shown with the results."""

from datetime import UTC, datetime

import pytest

from earthgrep.agent_schemas import (
    CheckLabel,
    EventType,
    ExampleSource,
    Label,
    LabelSource,
    Place,
    PlaceOrigin,
    SearchType,
    ShowFilter,
    new_id,
)
from earthgrep.chats import latest_labels
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import CheckVerdict
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import FindExamplesIn, SearchIn, ShowIn
from earthgrep_agents.v2.tools.checking import LENIENT_CENSORED, LENIENT_REASON, check_places, lenient
from earthgrep_agents.v2.tools.fake_examples import FakeExampleSources
from earthgrep_agents.v2.tools.find_examples import FindExamplesTool
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.show import ShowTool
from earthgrep_agents.v2.tools.testing import CARD, seed_search


def _place(origin=PlaceOrigin.example, source=ExampleSource.osm):
    return Place(id=new_id(), search_id=new_id(), origin=origin, source=source, lon=-116.0, lat=37.0,
                 created_at=datetime.now(UTC))  # fmt: skip


def _v(p, raw=CheckLabel.unsure, label=None, gsd=10.0, reason=None):
    return CheckVerdict(place_id=p.id, label=label or raw, raw_label=raw, image_source="sentinel2", image_gsd_m=gsd,
                        reason=reason)  # fmt: skip


@pytest.mark.parametrize(
    ("place", "kw", "want"),
    [
        (_place(), {}, CheckLabel.likely_yes),
        (_place(source=ExampleSource.wikidata), {}, CheckLabel.likely_yes),
        (_place(source=ExampleSource.places), {}, CheckLabel.likely_yes),
        (_place(origin=PlaceOrigin.result, source="search"), {}, CheckLabel.unsure),  # results: Haiku's unsure stands
        (_place(), {"gsd": 0.6}, CheckLabel.unsure),  # sharp image: unsure means unsure
        (_place(), {"raw": CheckLabel.sure_no, "label": CheckLabel.unsure}, CheckLabel.unsure),  # a capped "no"
        (_place(), {"raw": CheckLabel.likely_no}, CheckLabel.likely_no),
        # censored imagery (E1): a sharp image, Haiku unsure and its reason says why -> the source's word counts
        (_place(), {"gsd": 1.9, "reason": "censored: pixelated patch by a river"}, CheckLabel.likely_yes),
        (
            _place(source=ExampleSource.wikidata),
            {"gsd": 0.6, "reason": "Blurred compound, cannot tell"},
            CheckLabel.likely_yes,
        ),
        (
            _place(origin=PlaceOrigin.result, source="search"),
            {"gsd": 1.9, "reason": "censored: mosaic"},
            CheckLabel.unsure,
        ),  # results: still Haiku's call
        (_place(), {"gsd": 1.9, "raw": CheckLabel.likely_no, "reason": "censored: mosaic"}, CheckLabel.likely_no),
    ],
)
def test_lenient_rule(place, kw, want):
    v = lenient(_v(place, **kw), place)
    assert v.label is want
    if want is CheckLabel.likely_yes:
        assert v.raw_label is CheckLabel.unsure
        assert v.cap_reason == (LENIENT_CENSORED if kw.get("gsd", 10.0) < 5 else LENIENT_REASON)


class S2Unsure:
    """Every place: Haiku unsure on a 10 m Sentinel-2 image."""

    async def check(self, call, req, on_verdict=None):
        out = []
        for it in req.items:
            v = CheckVerdict(place_id=it.place_id, label=CheckLabel.unsure, raw_label=CheckLabel.unsure,
                             image_source="sentinel2", image_gsd_m=10.0, chip_id="c", reason="too coarse")  # fmt: skip
            if on_verdict:
                await on_verdict(v)
            out.append(v)
        return out


@pytest.mark.parametrize("on", [True, False])
async def test_sentinel2_unsure_examples_seed_the_search(on):
    ctx = await make_context(settings=AgentSettings(_env_file=None, AGENT_CHECK_LENIENT_EXAMPLES=on))  # type: ignore[call-arg]
    ctx.checker = S2Unsure()
    s = await seed_search(ctx, examples=0, rejected=0)
    inp = FindExamplesIn(search_id="s1", source="osm", osm_tags=["leisure=golf_course"], limit=10)
    out = (await FindExamplesTool(FakeExampleSources()).run(ctx, inp)).output
    labs = latest_labels(await ctx.store.labels_for_search(s.id))
    if on:
        assert out.total_accepted == 10
        assert all(lab.label is CheckLabel.likely_yes and lab.raw_label is CheckLabel.unsure for lab in labs.values())
        assert all(e.label is CheckLabel.likely_yes for e in ctx.events.of(EventType.check_result))
        assert (await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))).output.round == 1
    else:  # the labels stay unsure, but the examples still seed the search (results over an empty map)
        assert out.total_accepted == out.unverified == 10
        assert all(lab.label is CheckLabel.unsure for lab in labs.values())


async def test_unsure_examples_are_always_shown():
    ctx = await make_context()
    s = await seed_search(ctx)  # 8 accepted (sure_yes) examples + 1 rejected
    now = datetime.now(UTC)
    extra = [Place(id=new_id(), search_id=s.id, origin=PlaceOrigin.example, source=ExampleSource.wikidata,
                   lon=-116.0 + i / 10, lat=37.0, created_at=now) for i in range(2)]  # fmt: skip
    await ctx.store.add_places(extra)
    await ctx.store.add_labels([
        Label(id=new_id(), search_id=s.id, place_id=extra[0].id, label=CheckLabel.unsure, score=0.0,
              source=LabelSource.haiku, lon=-116.0, lat=37.0, created_at=now),
        Label(id=new_id(), search_id=s.id, place_id=extra[1].id, label=CheckLabel.likely_yes, score=0.5,
              raw_label=CheckLabel.unsure, cap_reason=LENIENT_REASON, source=LabelSource.haiku, lon=-115.9, lat=37.0,
              created_at=now),
    ])  # fmt: skip
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    out = (await ShowTool().run(ctx, ShowIn(search_id="s1", filter=ShowFilter.sure))).output
    show = ctx.events.of(EventType.show)[-1]
    assert {p.id for p in extra} <= set(show.place_ids)
    assert "2 unsure examples shown too" in (out.note or "")
    rnd = ctx.events.of(EventType.round)[-1]
    ex = [it for it in rnd.results if getattr(it, "example", False)]
    assert {it.place_id for it in ex} == {p.id for p in extra}
    assert all(it.ref and it.ref.startswith("e") for it in ex)
    assert sum(rnd.tier_counts.values()) == len(rnd.results) - 2  # tiers count the round's own results only
    # the sure examples (sure_yes) are not added: only unsure / leniently raised ones
    assert len(ex) == 2


async def test_check_places_stores_the_raised_label():
    ctx = await make_context()
    ctx.checker = S2Unsure()
    s = await seed_search(ctx, examples=0, rejected=0)
    p = _place().model_copy(update={"search_id": s.id})
    await ctx.store.add_places([p])
    v = await check_places(ctx, s.id, CARD, [p])
    assert v[p.id].label is CheckLabel.likely_yes
    lab = (await ctx.store.labels_for_search(s.id))[0]
    assert (lab.label, lab.score, lab.raw_label) == (CheckLabel.likely_yes, 0.5, CheckLabel.unsure)
