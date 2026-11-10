"""Checks and looks in time (older years, change pairs): the checker on fakes, then the check and look tools choosing
the year from the round or the search (checking.check_time)."""

import base64
import json
import uuid

import pytest

from earthgrep.agent_schemas import YEAR, ChangeInfo, CheckLabel, LlmPurpose, SearchType, Seen
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2 import checker as ck
from earthgrep_agents.v2.api import CallContext, CheckItem, CheckRequest
from earthgrep_agents.v2.fakes import FakeChipSource, FakeMeter, make_context
from earthgrep_agents.v2.schemas import CheckIn, LookIn, SearchIn
from earthgrep_agents.v2.tools.check import CheckTool
from earthgrep_agents.v2.tools.checking import CheckTime, check_time
from earthgrep_agents.v2.tools.look import LookTool
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import CARD, seed_search

CALL = CallContext(user_id="u1", purpose=LlmPurpose.agent, job_id="j1", search_id=uuid.uuid4())
CHANGE = ChangeInfo(direction="gained", line_from=0.1, line_to=0.2)


def answer(label="sure_yes", instead=""):
    text = json.dumps({"label": label, "seen": "clear", "reason": "what the image shows", "instead": instead})
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


class RecordingMeter(FakeMeter):
    def __init__(self, reply=lambda params: answer()):
        super().__init__()
        self.reply, self.params = reply, []

    async def create(self, call, **params):
        self.params.append((call, params))
        await super().create(call, **params)
        return self.reply(params)


def items(n):
    return [CheckItem(place_id=uuid.uuid4(), lon=-71.1 + i * 0.01, lat=42.3) for i in range(n)]


def settings(**kw):
    return AgentSettings(_env_file=None, **kw)


# ---- the checker ---------------------------------------------------------------------------------------------------


async def test_an_older_year_is_checked_on_an_image_of_that_year():
    src, meter = FakeChipSource(), RecordingMeter()
    out = await ck.HaikuChecker(meter, src, settings()).check(CALL, CheckRequest(card=CARD, items=items(2), year=2019))
    assert src.years == [2019, 2019]
    assert "taken 2019-07" in meter.params[0][1]["messages"][0]["content"][-1]["text"]
    assert all(v.label is CheckLabel.sure_yes for v in out)
    await ck.HaikuChecker(meter, src, settings()).check(CALL, CheckRequest(card=CARD, items=items(1)))
    assert src.years[-1] is None  # no year: the newest image, as before


def test_old_image_cap_compares_with_the_year_searched():
    volatile = CARD.model_copy(update={"volatile": True})
    chip = {"effective_gsd_m": 0.6, "captured": "2019-06-01"}
    assert ck.cap_label(CheckLabel.sure_no, Seen.clear, volatile, chip, year=2019)[1] is None
    label, why = ck.cap_label(CheckLabel.sure_no, Seen.clear, volatile, chip)  # no year: the newest
    assert label is CheckLabel.likely_no
    assert f"too old for {YEAR}" in (why or "")
    newer = {"effective_gsd_m": 0.6, "captured": "2023-06-01"}
    assert "too new for 2018" in (ck.cap_label(CheckLabel.sure_no, Seen.clear, volatile, newer, year=2018)[1] or "")


def test_a_dated_esri_chip_is_a_wayback_image():
    line = ck.image_line({"source": "esri", "effective_gsd_m": 0.6, "captured": "2017-05-04"}, 400)
    assert line.startswith("Image: Esri World Imagery Wayback, 400 m wide")
    assert "taken 2017-05" in line


@pytest.mark.parametrize(
    ("direction", "question"), [("gained", "BECAME the thing"), ("lost", "STOPPED BEING the thing")]
)
async def test_a_change_check_sends_the_before_and_after_pair(direction, question):
    src, meter, stored = FakeChipSource(), RecordingMeter(), {}

    async def store(cid, data):
        stored[cid] = data

    req = CheckRequest(card=CARD, items=items(1), year=2024, year_from=2018, direction=direction)
    [v] = await ck.HaikuChecker(meter, src, settings(), chip_store=store).check(CALL, req)
    assert sorted(src.years) == [2018, 2024]
    params = meter.params[0][1]
    content = params["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "image", "text"]
    text = content[-1]["text"]
    assert "Image 1 (before, 2018)" in text
    assert "taken 2018-07" in text
    assert "Image 2 (after, 2024)" in text
    assert "taken 2024-07" in text
    assert text.index("Image 1") < text.index("Image 2")
    system = " ".join(params["system"].split())
    assert question in system
    assert "BEFORE (from about 2018)" in system
    assert "AFTER (from about 2024)" in system
    assert "{year" not in system
    assert "golf" not in system.lower()  # the thing comes from the card, never from the prompt
    assert v.label is CheckLabel.sure_yes
    assert v.cap_reason is None
    assert v.chip_id in stored
    assert v.before_chip_id in stored
    assert v.chip_id != v.before_chip_id
    assert stored[v.chip_id] == base64.b64decode(content[1]["source"]["data"])  # chip_id is the after image


@pytest.mark.parametrize(
    ("missing", "direction", "haiku", "want", "capped"),
    [
        (2018, "gained", "sure_yes", "likely_yes", True),  # only after: the thing is there, the change is not seen
        (2018, "gained", "sure_no", "sure_no", False),  # not the thing after: it did not become it
        (2024, "gained", "sure_yes", "sure_no", False),  # only before: it was the thing already
        (2024, "gained", "sure_no", "unsure", True),  # not the thing before: the start only, no change seen
        (2024, "lost", "sure_yes", "unsure", True),  # the thing before: the start only, no change seen
        (2018, "lost", "sure_yes", "sure_no", False),  # still the thing after: not lost
    ],
)
async def test_a_change_check_with_one_image_answers_about_the_change(missing, direction, haiku, want, capped):
    its = items(1)
    src = FakeChipSource(fail={(its[0].lon, its[0].lat, missing)})
    meter = RecordingMeter(lambda p: answer(haiku, instead="park" if haiku == "sure_no" else ""))
    req = CheckRequest(card=CARD, items=its, year=2024, year_from=2018, direction=direction)
    [v] = await ck.HaikuChecker(meter, src, settings()).check(CALL, req)
    assert [b["type"] for b in meter.params[0][1]["messages"][0]["content"]] == ["image", "text"]
    assert "change check" not in meter.params[0][1]["system"]  # the plain question on the one image
    assert v.label is CheckLabel(want)
    assert (v.cap_reason is not None) == capped
    other = "before (2018)" if missing == 2018 else "after (2024)"
    assert not capped or f"no {other} image: one image cannot show the change" in (v.cap_reason or "")
    assert (v.before_chip_id is None) == (missing == 2018)
    assert v.instead is None or v.label is CheckLabel.sure_no  # a flipped answer drops "instead"


async def test_a_change_check_without_either_image_stays_unchecked():
    its = items(1)
    src = FakeChipSource(fail={(its[0].lon, its[0].lat)})
    req = CheckRequest(card=CARD, items=its, year=2024, year_from=2018, direction="gained")
    [v] = await ck.HaikuChecker(RecordingMeter(), src, settings()).check(CALL, req)
    assert v.label is None
    assert "no aerial image" in (v.error or "")


async def test_the_agents_look_gets_the_year_asked_for():
    hc = ck.HaikuChecker(RecordingMeter(), FakeChipSource(), settings())
    item = CheckItem(place_id=uuid.uuid4(), lon=-71.0, lat=42.0)
    assert (await hc.chip(item, 600, 512, 2018))["captured"] == "2018-07-01"
    assert (await hc.chip(item, 600, 512))["captured"] == "2023-07-01"


# ---- check_time and the tools ----------------------------------------------------------------------------------------


async def _round(**time):
    """A fake context with s1 (examples + round 1, checked), round 1 then moved to `time`."""
    ctx = await make_context()
    s = await seed_search(ctx)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    rnd = (await ctx.store.list_rounds(s.id))[0]
    rnd = await ctx.store.update_round(rnd.id, **time)
    s = await ctx.store.update_search(s.id, **{k: v for k, v in time.items() if k in ("year", "year_from")})
    return ctx, s, rnd


async def test_check_time():
    _, s, rnd = await _round()
    assert check_time(s, rnd) == CheckTime()  # the newest year: no year, today's images
    change = rnd.model_copy(update={"year": 2024, "year_from": 2018, "change": CHANGE})
    assert check_time(s, change) == CheckTime(2024, 2018, "gained")
    assert check_time(s, change, example=True) == CheckTime(2024)  # examples: the thing in the later year
    lost = change.model_copy(update={"change": CHANGE.model_copy(update={"direction": "lost"})})
    assert check_time(s, lost, example=True) == CheckTime(2018)  # lost: the thing in the earlier year
    older = s.model_copy(update={"time_kind": "older_year", "year": 2019})
    assert check_time(older) == CheckTime(2019)
    lost_search = s.model_copy(update={"time_kind": "change", "year": 2025, "year_from": 2020, "direction": "lost"})
    assert check_time(lost_search) == CheckTime(2020)


async def test_check_tool_checks_a_change_round_on_pairs_and_examples_on_one_year():
    ctx, _, _ = await _round(year=2024, year_from=2018, change=CHANGE)
    await CheckTool().run(ctx, CheckIn(search_id="s1"))
    req = ctx.checker.requests[-1]
    assert (req.year, req.year_from, req.direction) == (2024, 2018, "gained")
    await CheckTool().run(ctx, CheckIn(search_id="s1", target="examples", recheck=True))
    req = ctx.checker.requests[-1]
    assert (req.year, req.year_from, req.direction) == (2024, None, None)


async def test_check_tool_checks_an_older_year_round_on_that_year():
    ctx, _, _ = await _round(year=2019)
    await CheckTool().run(ctx, CheckIn(search_id="s1"))
    assert ctx.checker.requests[-1].year == 2019


async def test_look_shows_a_change_round_as_before_and_after():
    ctx, _, _ = await _round(year=2024, year_from=2018, change=CHANGE)
    res = await LookTool().run(ctx, LookIn(search_id="s1", places=["r1.3", "e2"]))
    out = res.output
    assert [(lk.ref, lk.side, lk.year, lk.captured) for lk in out.looked] == [
        ("r1.3", "before", 2018, "2018-07"), ("r1.3", "after", 2024, "2024-07"), ("e2", None, 2024, "2024-07"),
    ]  # fmt: skip
    assert [lk.image for lk in out.looked] == [1, 2, 3]
    assert res.blocks[0]["text"].startswith("Image 1: r1.3 (before, 2018) · fake")
    assert res.blocks[2]["text"].startswith("Image 2: r1.3 (after, 2024) · fake")
    assert ctx.look_images == 3


async def test_look_year_input_picks_the_photos_year():
    ctx, _, _ = await _round()
    out = (await LookTool().run(ctx, LookIn(search_id="s1", places=["r1.3"], year=2019))).output
    assert [(lk.side, lk.year, lk.captured) for lk in out.looked] == [(None, 2019, "2019-07")]
    out = (await LookTool().run(ctx, LookIn(search_id="s1", places=["r1.4"]))).output
    assert [(lk.year, lk.captured) for lk in out.looked] == [(None, "2023-07")]  # the newest: as before


async def test_the_newest_side_of_a_change_pair_is_the_newest_image():
    """year 2025 asks for the newest image (NAIP, orthophotos), not for a dated year image."""
    src, meter = FakeChipSource(), RecordingMeter()
    req = CheckRequest(card=CARD, items=items(1), year=YEAR, year_from=2018, direction="gained")
    await ck.HaikuChecker(meter, src, settings()).check(CALL, req)
    assert set(src.years) == {2018, None}


def test_a_two_year_old_photo_keeps_a_sure_no():
    """The newest NAIP (2023) on a 2025 search: no old-photo cap (Linus 6 Nov); three years still caps."""
    volatile = CARD.model_copy(update={"volatile": True})
    two = {"effective_gsd_m": 0.6, "captured": f"{YEAR - 2}-08-01"}
    assert ck.cap_label(CheckLabel.sure_no, Seen.clear, volatile, two) == (CheckLabel.sure_no, None)
    three = {"effective_gsd_m": 0.6, "captured": f"{YEAR - 3}-08-01"}
    assert ck.cap_label(CheckLabel.sure_no, Seen.clear, volatile, three)[0] is CheckLabel.likely_no


def test_only_sharpness_caps_count_as_coarse_imagery():
    from datetime import UTC, datetime

    from earthgrep.agent_schemas import Label, LabelSource
    from earthgrep_agents.v2.tools.check import image_capped

    def lab(reason):
        return Label(
            id=uuid.uuid4(), search_id=uuid.uuid4(), place_id=uuid.uuid4(), label=CheckLabel.likely_no, score=-0.5,
            source=LabelSource.haiku, cap_reason=reason, lon=0, lat=0, created_at=datetime.now(UTC),
        )  # fmt: skip

    assert not image_capped(lab("image from 2020, too old for 2025 to rule out a fast-changing thing"))
    assert not image_capped(lab("no after (2025) image: one image cannot show the change"))
    assert image_capped(lab("partial image (60% covered); image from 2020, too old for 2025"))
    assert image_capped(lab("image too coarse: a 5 m feature is 0.5 px at 10 m"))


# ---- a change with a second thing (search(was=...)) ------------------------------------------------------------------

FARM = CARD.model_copy(update={"label": "Farmland", "features": ["open cultivated fields", "field boundaries"]})


@pytest.mark.parametrize(("side", "year"), [("before", 2018), ("after", 2024)])
async def test_a_change_check_with_was_asks_for_the_second_thing_on_its_image(side, year):
    """Anthony's "farm land converted to solar" (9 Nov 2026): forest that became solar passed a check that never
    asked what the place was before."""
    src, meter = FakeChipSource(), RecordingMeter()
    req = CheckRequest(
        card=CARD, items=items(1), year=2024, year_from=2018, direction="gained", was_card=FARM, was_side=side
    )
    await ck.HaikuChecker(meter, src, settings()).check(CALL, req)
    params = meter.params[0][1]
    system = " ".join(params["system"].split())
    assert f"On the {side} image (from about {year})" in system
    assert "{side}" not in system
    assert "{year}" not in system
    assert "farmland" not in system.lower()  # the second thing comes from its card, never from the prompt
    text = params["messages"][0]["content"][-1]["text"]
    assert f"SECOND thing, required on the {side} image: Farmland" in text
    assert "- open cultivated fields" in text
    assert text.index("Thing searched for") < text.index("SECOND thing") < text.index("Image 1")


async def test_a_change_check_without_was_or_without_a_pair_has_no_second_thing():
    src, meter = FakeChipSource(), RecordingMeter()
    pair = CheckRequest(card=CARD, items=items(1), year=2024, year_from=2018, direction="gained")
    one_year = CheckRequest(card=CARD, items=items(1), year=2024, was_card=FARM)  # an example: one image
    await ck.HaikuChecker(meter, src, settings()).check(CALL, pair)
    await ck.HaikuChecker(meter, src, settings()).check(CALL, one_year)
    for _, params in meter.params:
        assert "second condition" not in params["system"]
        assert "SECOND thing" not in params["messages"][0]["content"][-1]["text"]


@pytest.mark.parametrize(("was_year", "side"), [(None, "before"), ("earlier", "before"), ("later", "after")])
async def test_check_tool_sends_the_was_searchs_card_with_a_change_round(was_year, side):
    ctx, _, _ = await _round(
        year=2024, year_from=2018, change=CHANGE.model_copy(update={"was": "s2", "was_year": was_year})
    )
    other = await seed_search(ctx, title="Farmland")
    await ctx.store.update_search(other.id, concept_card=FARM)
    await CheckTool().run(ctx, CheckIn(search_id="s1"))
    req = ctx.checker.requests[-1]
    assert req.was_card == FARM
    assert req.was_side == side
    await CheckTool().run(ctx, CheckIn(search_id="s1", target="examples", recheck=True))
    assert ctx.checker.requests[-1].was_card is None  # examples: one image, no change


async def test_check_tool_without_was_sends_no_second_card():
    ctx, _, _ = await _round(year=2024, year_from=2018, change=CHANGE)
    await CheckTool().run(ctx, CheckIn(search_id="s1"))
    assert ctx.checker.requests[-1].was_card is None
