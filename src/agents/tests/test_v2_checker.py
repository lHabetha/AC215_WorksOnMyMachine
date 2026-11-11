"""The Haiku checker (v2/checker.py) on fakes: prompt contents, structured output, caps, failures, chip storage."""

import base64
import json
import uuid

import anthropic
import httpx
import pytest

from earthgrep.agent_schemas import CheckBias, CheckLabel, ConceptCard, LlmPurpose, Seen
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2 import checker as ck
from earthgrep_agents.v2.api import CallContext, CheckItem, CheckRequest
from earthgrep_agents.v2.fakes import FakeChecker, FakeChipSource, FakeMeter

CARD = ConceptCard(
    label="Golf course",
    features=["fairways of mown grass", "sand bunkers", "greens"],
    look_alikes=["park", "cemetery"],
    typical_size_m=800,
    min_feature_m=20,
)
CALL = CallContext(user_id="u1", purpose=LlmPurpose.agent, job_id="j1", search_id=uuid.uuid4())


def answer(label="sure_yes", seen="clear", reason="fairways and bunkers", instead=""):
    text = json.dumps({"label": label, "seen": seen, "reason": reason, "instead": instead})
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


class RecordingMeter(FakeMeter):
    """FakeMeter that records the params and answers per call from a function of the request."""

    def __init__(self, reply=lambda params: answer()):
        super().__init__()
        self.reply, self.params = reply, []

    async def create(self, call, **params):
        self.params.append((call, params))
        await super().create(call, **params)
        return self.reply(params)


def items(n=3, geometry=True):
    out = []
    for i in range(n):
        lon, lat = -71.1 + i * 0.01, 42.3
        d = 0.003
        g = {"type": "Polygon", "coordinates": [[[lon - d, lat - d], [lon + d, lat - d], [lon + d, lat + d],
                                                 [lon - d, lat + d], [lon - d, lat - d]]]}  # fmt: skip
        out.append(CheckItem(place_id=uuid.uuid4(), lon=lon, lat=lat, geometry=g if geometry else None))
    return out


def settings(**kw):
    return AgentSettings(_env_file=None, **kw)


async def test_checks_every_item_and_streams_verdicts():
    meter, stored, streamed = RecordingMeter(), {}, []

    async def store(cid, data):
        stored[cid] = data

    async def on_verdict(v):
        streamed.append(v)

    hc = ck.HaikuChecker(meter, FakeChipSource(), settings(), chip_store=store)
    its = items(3)
    out = await hc.check(CALL, CheckRequest(card=CARD, items=its), on_verdict)
    assert [v.place_id for v in out] == [i.place_id for i in its]
    assert len(streamed) == 3
    assert all(v.label is CheckLabel.sure_yes and v.raw_label is CheckLabel.sure_yes for v in out)
    assert all(v.seen is Seen.clear and v.chip_id in stored for v in out)
    assert all(stored[v.chip_id][:3] == b"\xff\xd8\xff" for v in out)  # JPEG, outlined
    assert all(c.purpose is LlmPurpose.check and c.search_id == CALL.search_id for c, _ in meter.params)


async def test_haiku_sees_card_and_image_but_never_name_or_coordinates():
    meter = RecordingMeter()
    req = CheckRequest(card=CARD, items=items(1), bias=CheckBias.exclude, exclude=["cemetery"])
    await ck.HaikuChecker(meter, FakeChipSource(), settings()).check(CALL, req)
    _, params = meter.params[0]
    assert params["model"] == "claude-haiku-5-5"
    assert params["output_config"]["format"]["schema"] == ck.VERDICT_SCHEMA
    assert "DRAFT" not in params["system"]
    assert "sure_no" in params["system"]
    assert "Censored imagery" in params["system"]  # the pixelated-site rule (E1, 10 Nov)
    image, text = params["messages"][0]["content"]
    assert base64.b64decode(image["source"]["data"])[:3] == b"\xff\xd8\xff"
    assert image["source"]["media_type"] == "image/jpeg"
    t = text["text"]
    assert "Golf course" in t
    assert "bunkers" in t
    assert "cemetery" in t  # look-alikes and the exclude bias
    assert "outlined in yellow" in t
    assert "taken 2023-07" in t
    assert "-71.1" not in t
    assert "42.3" not in t


@pytest.mark.parametrize(
    ("raw", "seen", "chip", "card_kw", "want", "why"),
    [
        (CheckLabel.sure_yes, Seen.clear, {"effective_gsd_m": 0.6}, {}, CheckLabel.sure_yes, None),
        (CheckLabel.sure_yes, Seen.clear, {"effective_gsd_m": 10.0}, {}, CheckLabel.likely_yes, "too coarse"),
        (CheckLabel.sure_no, Seen.clear, {"effective_gsd_m": 10.0}, {"min_feature_m": 15}, CheckLabel.unsure, "coarse"),
        (CheckLabel.sure_no, Seen.limited, {"effective_gsd_m": 0.6, "coverage": 0.5}, {}, CheckLabel.likely_no,
         "partial"),
        (CheckLabel.likely_no, Seen.not_visible, {"effective_gsd_m": 0.6}, {}, CheckLabel.unsure, "not visible"),
        (CheckLabel.sure_no, Seen.clear, {"effective_gsd_m": 0.6, "captured": "2022-06-01"}, {"volatile": True},
         CheckLabel.likely_no, "too old"),
        (CheckLabel.sure_no, Seen.clear, {"effective_gsd_m": 0.6, "captured": "2024-06-01"}, {"volatile": True},
         CheckLabel.sure_no, None),
        (CheckLabel.unsure, Seen.not_visible, {"effective_gsd_m": 10.0}, {}, CheckLabel.unsure, None),
        # E3: a 2 km NAIP chip at 512 px (3.9 m) keeps a sure answer on a 20 m feature (5.1 px) ...
        (CheckLabel.sure_yes, Seen.clear, {"effective_gsd_m": 3.906}, {}, CheckLabel.sure_yes, None),
        (CheckLabel.sure_no, Seen.clear, {"effective_gsd_m": 3.906}, {}, CheckLabel.sure_no, None),
        # ... but not on a 10 m feature (2.6 px), and 2-3 m pixels still cap a 10 m feature
        (CheckLabel.sure_yes, Seen.clear, {"effective_gsd_m": 3.906}, {"min_feature_m": 10}, CheckLabel.likely_yes,
         "too coarse"),
    ],
)  # fmt: skip
def test_cap_label(raw, seen, chip, card_kw, want, why):
    card = CARD.model_copy(update=card_kw)
    label, reason = ck.cap_label(raw, seen, card, chip)
    assert label is want
    if why is None:
        assert reason is None
    else:
        assert why in (reason or "")


async def test_capped_label_keeps_the_raw_one():
    meter = RecordingMeter(lambda p: answer("sure_no", instead="Parking lot"))
    out = await ck.HaikuChecker(meter, FakeChipSource(coverage=0.6), settings()).check(
        CALL, CheckRequest(card=CARD, items=items(1))
    )
    v = out[0]
    assert (v.label, v.raw_label) == (CheckLabel.likely_no, CheckLabel.sure_no)
    assert "partial" in (v.cap_reason or "")
    assert v.instead == "Parking lot"


async def test_failures_leave_items_unchecked_and_the_check_finishes():
    its = items(3)
    replies = iter([answer(), {"content": [{"type": "text", "text": "I cannot help"}]}])
    meter = RecordingMeter(lambda p: next(replies))
    src = FakeChipSource(fail={(its[2].lon, its[2].lat)})
    out = await ck.HaikuChecker(meter, src, settings(haiku_concurrency=1)).check(
        CALL, CheckRequest(card=CARD, items=its)
    )
    labels = [v.label for v in out]
    assert labels.count(CheckLabel.sure_yes) == 1
    assert labels.count(None) == 2
    errors = {v.error or "" for v in out if v.label is None}
    assert "no usable answer" in errors
    assert any("no aerial image" in e for e in errors)


def _api_error(cls, status):
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("x", response=httpx.Response(status, request=req), body=None)


async def test_rate_limits_retry_and_missing_model_falls_back(monkeypatch):
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(ck.asyncio, "sleep", no_sleep)
    errors = [_api_error(anthropic.RateLimitError, 429), _api_error(anthropic.NotFoundError, 404)]

    class Flaky(RecordingMeter):
        async def create(self, call, **params):
            if errors:
                self.params.append((call, params))
                raise errors.pop(0)
            return await super().create(call, **params)

    meter = Flaky()
    out = await ck.HaikuChecker(meter, FakeChipSource(), settings()).check(
        CALL, CheckRequest(card=CARD, items=items(1))
    )
    assert out[0].label is CheckLabel.sure_yes
    assert [p["model"] for _, p in meter.params] == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-haiku-4-5"]


def test_chip_width():
    pt = CheckItem(place_id=uuid.uuid4(), lon=-71.0, lat=42.0)
    assert ck.chip_width(pt, CARD) == 960  # 1.2 x typical
    assert ck.chip_width(pt, CARD.model_copy(update={"typical_size_m": None})) == 600
    assert ck.chip_width(pt.model_copy(update={"size_m": 5000}), CARD) == 4000
    small = items(1)[0]  # ~490 x 660 m outline: 1.6 x 660
    assert 1050 <= ck.chip_width(small, CARD.model_copy(update={"typical_size_m": None})) <= 1070


async def test_a_given_system_prompt_replaces_the_packaged_one():
    """evals.check_calibration --check-system: old and new prompts on the same chips."""
    meter = RecordingMeter(lambda params: answer("likely_yes", "limited", "censored: pixelated site by a river"))
    checker = ck.HaikuChecker(meter, FakeChipSource(), settings(), system_prompt="You are a custom checker.")
    out = await checker.check(CALL, CheckRequest(card=CARD, items=items(1)))
    assert meter.params[0][1]["system"] == "You are a custom checker."
    assert out[0].label is CheckLabel.likely_yes
    assert out[0].seen is Seen.limited
    assert out[0].reason.startswith("censored:")


def test_parse_answer_and_prompt_version():
    assert ck.parse_answer('{"label": "likely_no", "seen": "clear", "reason": "r", "instead": "farm"}') == (
        CheckLabel.likely_no, Seen.clear, "r", "farm",
    )  # fmt: skip
    assert ck.parse_answer('{"label": "sure_yes", "seen": "x", "reason": "", "instead": "farm"}') == (
        CheckLabel.sure_yes, None, None, None,
    )  # fmt: skip
    assert ck.parse_answer("nope")[0] is None
    assert ck.prompt_version().startswith("check-")
    for bias in ("strict", "lenient", "exclude"):
        assert ck.bias_text(CheckBias(bias), ["park"])
    assert ck.bias_text(CheckBias.none, []) == ""


async def test_fake_checker_stores_real_images():
    stored = {}

    async def store(cid, data):
        stored[cid] = data

    out = await FakeChecker(chip_store=store).check(CALL, CheckRequest(card=CARD, items=items(4)))
    assert {v.chip_id for v in out if v.label is not None} <= set(stored)
    assert all(b[:3] == b"\xff\xd8\xff" for b in stored.values())


def test_extent_of_shapely_tuple_geometry() -> None:
    """osm_pg returns shapely `mapping()` outlines (nested tuples); the extent must read them like lists (CP3)."""
    from earthgrep_agents.v2.checker import _extent_m

    ring = ((-71.0, 42.0), (-70.99, 42.0), (-70.99, 42.01), (-71.0, 42.0))
    as_tuples = _extent_m({"type": "Polygon", "coordinates": (ring,)}, 42.0)
    as_lists = _extent_m({"type": "Polygon", "coordinates": [[list(p) for p in ring]]}, 42.0)
    assert as_tuples == as_lists
    assert as_tuples is not None
    assert 1000 < as_tuples < 1200
    assert _extent_m({"type": "MultiPolygon", "coordinates": ((ring,),)}, 42.0) == as_tuples


def test_coarse_px_is_a_setting():
    chip = {"effective_gsd_m": 3.906}
    assert ck.cap_label(CheckLabel.sure_yes, Seen.clear, CARD, chip, coarse_px=8)[0] is CheckLabel.likely_yes
    assert AgentSettings(_env_file=None).check_coarse_px == ck.COARSE_PX == 5.0


class CachingChipSource(FakeChipSource):
    """Like ToolsChipSource: the source caches each chip under its chip_id (what GET /api/v1/chips serves)."""

    stores_chips = True

    def __init__(self) -> None:
        super().__init__()
        self.cache: dict[str, bytes] = {}

    async def outlined_chip(self, lon, lat, geometry, size_m, px, year=None):
        chip = await super().outlined_chip(lon, lat, geometry, size_m, px, year)
        self.cache[str(chip["chip_id"])] = chip["image_bytes"]
        return chip


@pytest.mark.parametrize("source_stores", [False, True])
async def test_the_app_shows_exactly_the_bytes_haiku_saw(source_stores):
    """The chip_id of a verdict (chip_url in check_result events, the app's thumbnail and its large view) names the
    very bytes sent to Haiku: same crop, same outline, same JPEG, not a re-render."""
    meter, stored = RecordingMeter(), {}

    async def store(cid, data):
        stored[cid] = data

    src = CachingChipSource() if source_stores else FakeChipSource()
    out = await ck.HaikuChecker(meter, src, settings(), chip_store=store).check(
        CALL, CheckRequest(card=CARD, items=items(3))
    )
    served = src.cache if source_stores else stored  # where GET /api/v1/chips/{id} reads
    sent = [base64.b64decode(p["messages"][0]["content"][0]["source"]["data"]) for _, p in meter.params]
    assert sorted(served[v.chip_id] for v in out) == sorted(sent)
    assert not source_stores or not stored  # a source that serves its chips is not stored twice


async def test_verdicts_name_the_imagery_and_coarse_images_are_reported():
    from earthgrep_agents.v2.tools.checking import coarse_note

    class S2Where(FakeChipSource):
        """Sentinel-2 for the first item (as at the Nevada test site, where NAIP has no images), NAIP elsewhere."""

        def __init__(self, s2_at):
            super().__init__()
            self.s2_at = s2_at

        async def outlined_chip(self, lon, lat, geometry, size_m, px, year=None):
            chip = await super().outlined_chip(lon, lat, geometry, size_m, px, year)
            if (lon, lat) == self.s2_at:
                return chip | {"source": "sentinel2", "native_gsd_m": 10.0, "effective_gsd_m": 10.0}
            return chip | {"source": "naip"}

    its = items(3)
    out = await ck.HaikuChecker(RecordingMeter(), S2Where((its[0].lon, its[0].lat)), settings()).check(
        CALL, CheckRequest(card=CARD, items=its)
    )
    assert (out[0].image_source, out[0].image_gsd_m) == ("sentinel2", 10.0)
    assert out[1].image_source == "naip"
    assert out[1].image_gsd_m is not None
    assert out[1].image_gsd_m < 5
    note = coarse_note(out)
    assert note is not None
    assert note.startswith("1 of 3 images were Sentinel-2 satellite images at 10 m per pixel")
    assert coarse_note(out[1:]) is None


@pytest.mark.parametrize(("source", "native", "haiku_px"), [("naip", 0.6, 1024), ("sentinel2", 10.0, 512)])
async def test_wide_chips_get_1024_px_unless_the_source_is_coarse(source, native, haiku_px):
    import io

    from PIL import Image

    class Src(FakeChipSource):
        async def outlined_chip(self, lon, lat, geometry, size_m, px, year=None):
            chip = await super().outlined_chip(lon, lat, geometry, size_m, px, year)
            return chip | {"source": source, "native_gsd_m": native, "effective_gsd_m": max(native, size_m / px)}

    meter, stored = RecordingMeter(), {}

    async def store(cid, data):
        stored[cid] = data

    src = Src()
    wide = CheckItem(place_id=uuid.uuid4(), lon=-71.0, lat=42.0, size_m=1500)
    narrow = CheckItem(place_id=uuid.uuid4(), lon=-71.1, lat=42.0, size_m=600)
    out = await ck.HaikuChecker(meter, src, settings(), chip_store=store).check(
        CALL, CheckRequest(card=CARD, items=[wide, narrow])
    )
    sizes = sorted(Image.open(io.BytesIO(base64.b64decode(p["messages"][0]["content"][0]["source"]["data"]))).size[0]
                   for _, p in meter.params)  # fmt: skip
    assert sizes == sorted([haiku_px, 512])
    assert max(Image.open(io.BytesIO(b)).size[0] for b in stored.values()) == 1024  # the app gets the fetched chip
    v = next(v for v in out if v.place_id == wide.place_id)
    assert v.image_gsd_m == (round(1500 / 1024, 2) if native < 5 else 10.0)
    assert ck.chip_pixels(1000, settings()) == 512
    assert ck.chip_pixels(1001, settings()) == 1024
    assert ck.chip_pixels(1500, settings(AGENT_CHIP_PX_WIDE=768)) == 768


def test_esri_images_carry_no_date():
    line = ck.image_line({"source": "esri", "effective_gsd_m": 0.59, "captured": None}, 300)
    assert line.startswith("Image: Esri World Imagery (date unknown), 300 m wide")
    assert "taken" not in line
    volatile = CARD.model_copy(update={"volatile": True})
    assert ck.cap_label(CheckLabel.sure_no, Seen.clear, volatile, {"effective_gsd_m": 0.6, "captured": None})[1] is None


async def test_a_search_result_is_judged_as_a_part_of_the_thing():
    """11 Nov: a result box is a patch of ground the search matched. Haiku judged the box itself and said no on
    the grass between an airport's runways; the image line and the system prompt now say what the box is."""
    meter = RecordingMeter()
    result, example = items(2)
    result.result = True
    await ck.HaikuChecker(meter, FakeChipSource(), settings()).check(CALL, CheckRequest(card=CARD, items=[result]))
    await ck.HaikuChecker(meter, FakeChipSource(), settings()).check(CALL, CheckRequest(card=CARD, items=[example]))
    texts = [p["messages"][0]["content"][1]["text"] for _, p in meter.params]
    assert texts[0].endswith("North is up. The yellow box marks a search result.")
    assert texts[1].endswith(f"North is up. {ck.OUTLINED}")
    assert "the image line says the yellow box marks a search result" in meter.params[0][1]["system"]


async def test_a_censored_unsure_answer_gets_one_wider_look():
    """E1 (10 Nov): Haiku unsure on a pixelated site -> the same place at twice the width, once."""
    answers = iter([
        answer("unsure", "limited", "censored: pixelated patch fills the outline"),
        answer("likely_yes", "limited", "censored: pixelated site by a river with a switchyard"),
    ])  # fmt: skip
    meter = RecordingMeter(lambda params: next(answers))
    out = await ck.HaikuChecker(meter, FakeChipSource(), settings()).check(
        CALL, CheckRequest(card=CARD, items=items(1))
    )
    assert len(meter.params) == 2
    texts = [p["messages"][0]["content"][1]["text"] for _, p in meter.params]
    assert "1061 m wide" in texts[0]  # 1.6 x the outline
    assert "2122 m wide" in texts[1]  # twice that
    assert out[0].label is CheckLabel.likely_yes
    assert out[0].cap_reason == "second look 2122 m wide: the 1061 m image was censored and unsure"
    # not censored, or already decided: one look only; the flag turns it off
    meter = RecordingMeter(lambda params: answer("unsure", "limited", "cloud over the outline"))
    await ck.HaikuChecker(meter, FakeChipSource(), settings()).check(CALL, CheckRequest(card=CARD, items=items(1)))
    assert len(meter.params) == 1
    meter = RecordingMeter(lambda params: answer("unsure", "limited", "censored: mosaic"))
    s = settings(check_censored_retry=False)
    await ck.HaikuChecker(meter, FakeChipSource(), s).check(CALL, CheckRequest(card=CARD, items=items(1)))
    assert len(meter.params) == 1
    assert ck.censored_unsure(out[0]) is False  # likely_yes: decided
