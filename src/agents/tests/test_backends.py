import pytest

from earthgrep_agents.backends import ChipUnavailable, EarthgrepTools, ToolError
from earthgrep_tools import Chip, OsmFindResult, Place
from earthgrep_tools import ToolError as ToolsError


class StubTools:
    """Stands in for the earthgrep_tools module: real result models, no network."""

    ToolError = ToolsError

    async def osm_find(self, tags, region=None, bbox=None, limit=50):
        ring = [[-71.1, 42.3], [-71.0, 42.3], [-71.0, 42.4], [-71.1, 42.3]]
        places = [
            Place(
                osm_id="way/1",
                osm_type="way",
                name="A",
                tags={},
                lon=-71.05,
                lat=42.35,
                kind="polygon",
                geometry={"type": "Polygon", "coordinates": [ring]},
            ),
            Place(osm_id="node/2", osm_type="node", name=None, tags={}, lon=-71.2, lat=42.2, kind="point"),
        ]
        return OsmFindResult(
            places=places, total=2, sampled=False, complete=True, filters=tags, area="US-MA", endpoint=None
        )

    async def imagery_chip(self, lon, lat, size_m=400, px=512):
        if lon > 0:
            return Chip(chip_id="c0", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, reason="at sea")
        return Chip(
            chip_id="c1", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, png_bytes=b"png", coverage=1.0
        )

    async def geocode(self, text, country="us"):
        raise ToolsError("nominatim", "Nominatim is busy, try again in a minute", 503)


@pytest.fixture
def tools():
    t = EarthgrepTools()
    t.t = StubTools()  # ty: ignore[invalid-assignment]
    return t


async def test_osm_result_becomes_dicts_with_summary(tools):
    res = await tools.osm_find(["leisure=golf_course"], "US-MA", None, 20)
    assert [p["kind"] for p in res["places"]] == ["polygon", "point"]
    assert res["total"] == 2
    assert res["summary"]


async def test_chip_without_imagery_raises_with_reason(tools):
    assert (await tools.imagery_chip(-71.0, 42.3, 400, 512))["png_bytes"] == b"png"
    with pytest.raises(ChipUnavailable, match="at sea"):
        await tools.imagery_chip(10.0, 42.3, 400, 512)


async def test_tool_errors_keep_their_message_for_the_model(tools):
    with pytest.raises(ToolError, match="Nominatim is busy"):
        await tools.geocode("Boston")


# ---- AnthropicLLM: second key ----------------------------------------------------------------------------------------

import anthropic  # noqa: E402
import fakeredis  # noqa: E402
import httpx  # noqa: E402

from earthgrep_agents.backends import AnthropicLLM, LLMUnavailable  # noqa: E402


def _status_error(cls: type, status: int, message: str) -> Exception:
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls(message, response=httpx.Response(status, request=req), body=None)


class _Client:
    """Stands in for AsyncAnthropic: `beta.messages.create` raises the queued errors, then answers with its name."""

    def __init__(self, name: str, errors: list[Exception] | None = None) -> None:
        self.name, self.errors, self.calls = name, list(errors or []), 0
        self.beta = self
        self.messages = self

    async def create(self, **params):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return self.name


def _llm(first: _Client, second: _Client | None = None) -> AnthropicLLM:
    llm = AnthropicLLM(fakeredis.FakeAsyncRedis(), 4, api_key="k1", api_key_fallback="k2" if second else None)
    llm.clients = [c for c in (first, second) if c]  # ty: ignore[invalid-assignment]
    return llm


@pytest.mark.parametrize(
    "error",
    [
        _status_error(anthropic.AuthenticationError, 401, "invalid x-api-key"),
        _status_error(anthropic.RateLimitError, 429, "rate limited"),
        _status_error(anthropic.BadRequestError, 400, "Your credit balance is too low to access the Anthropic API."),
        _status_error(anthropic.BadRequestError, 400, "You have reached your specified workspace API usage limits."),
    ],
)
async def test_key_problem_switches_to_second_key_and_stays(error):
    a, b = _Client("a", [error]), _Client("b")
    llm = _llm(a, b)
    assert await llm.create(model="m", messages=[]) == "b"
    assert await llm.create(model="m", messages=[]) == "b"  # stays on the second key
    assert (a.calls, b.calls) == (1, 2)


async def test_first_key_is_tried_again_after_cooldown():
    a, b = _Client("a", [_status_error(anthropic.AuthenticationError, 401, "bad key")]), _Client("b")
    llm = _llm(a, b)
    assert await llm.create(model="m", messages=[]) == "b"
    llm.switched_at -= AnthropicLLM.KEY_COOLDOWN_S + 1
    assert await llm.create(model="m", messages=[]) == "a"


async def test_overload_does_not_switch_keys():
    a, b = _Client("a", [_status_error(anthropic.InternalServerError, 529, "overloaded")]), _Client("b")
    with pytest.raises(LLMUnavailable):
        await _llm(a, b).create(model="m", messages=[])
    assert b.calls == 0


async def test_both_keys_failing_is_llm_unavailable():
    err = _status_error(anthropic.BadRequestError, 400, "Your credit balance is too low")
    a, b = _Client("a", [err]), _Client("b", [err])
    with pytest.raises(LLMUnavailable, match="credits"):
        await _llm(a, b).create(model="m", messages=[])


async def test_single_key_fails_without_switching():
    a = _Client("a", [_status_error(anthropic.AuthenticationError, 401, "bad key")])
    with pytest.raises(LLMUnavailable, match="rejected"):
        await _llm(a).create(model="m", messages=[])


class _StreamClient(_Client):
    """`beta.messages.stream(**params)`: an async context manager that raises the queued error on enter."""

    def stream(self, **params):
        outer = self

        class Mgr:
            async def __aenter__(self):
                outer.calls += 1
                if outer.errors:
                    raise outer.errors.pop(0)
                return outer.name

            async def __aexit__(self, *exc):
                return None

        return Mgr()


async def test_stream_switches_key_on_open():
    a = _StreamClient("a", [_status_error(anthropic.RateLimitError, 429, "rate limited")])
    b = _StreamClient("b")
    llm = _llm(a, b)
    async with llm.stream(model="m", messages=[], _fallbacks=True) as s:
        assert s == "b"
    assert (a.calls, b.calls) == (1, 1)


async def test_stream_errors_in_the_body_propagate_and_overload_is_unavailable():
    llm = _llm(_StreamClient("a"))
    with pytest.raises(KeyError):
        async with llm.stream(model="m", messages=[]):
            raise KeyError("body")
    over = _StreamClient("a", [_status_error(anthropic.InternalServerError, 529, "overloaded")])
    with pytest.raises(LLMUnavailable):
        async with _llm(over, _StreamClient("b")).stream(model="m", messages=[]):
            pass
    bad = _StreamClient("a", [_status_error(anthropic.BadRequestError, 400, "bad param")])
    with pytest.raises(anthropic.BadRequestError):
        async with _llm(bad).stream(model="m", messages=[]):
            pass
