"""The helpers moved out of harness.py (chips, geometry, seeds) work on their own, without a Harness."""

import time

import pytest

from earthgrep_agents.backends import ChipUnavailable, ToolError
from earthgrep_agents.chips import ChipFetcher, image_type
from earthgrep_agents.fakes import FakeTools
from earthgrep_agents.geometry import in_geometry, metres


async def _no_sleep(_s):
    return None


class Flaky(FakeTools):
    def __init__(self, fails, message="pc: HTTP 429: rate limit"):
        super().__init__()
        self.fails, self.message = fails, message

    async def imagery_chip(self, lon, lat, size_m, px):
        if self.fails:
            self.fails -= 1
            raise ToolError(self.message)
        return await super().imagery_chip(lon, lat, size_m, px)


async def test_fetcher_retries_rate_limits(monkeypatch):
    monkeypatch.setattr("earthgrep_agents.chips.asyncio.sleep", _no_sleep)
    f = ChipFetcher(Flaky(2))
    chip = await f.fetch(-71.0, 42.3, 400, 512, time.monotonic() + 600)
    assert chip["chip_id"]
    assert f.retries == 2
    assert f.skipped == 0


async def test_fetcher_does_not_retry_other_errors():
    f = ChipFetcher(Flaky(1, "no imagery here"))
    with pytest.raises(ToolError):
        await f.fetch(-71.0, 42.3, 400, 512, time.monotonic() + 600)
    assert f.retries == 0


async def test_fetcher_skips_past_the_deadline():
    f = ChipFetcher(FakeTools())
    f.cooldown_until = time.monotonic() + 100
    with pytest.raises(ChipUnavailable, match="rate-limiting"):
        await f.fetch(-71.0, 42.3, 400, 512, time.monotonic() + 10)
    assert f.skipped == 1


def test_geometry_and_image_type():
    assert metres(-71.0, 42.0, -71.0, 42.001) == pytest.approx(110.54)
    holed = {
        "type": "Polygon",
        "coordinates": [
            [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
            [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]],
        ],
    }
    assert in_geometry(1, 1, holed)
    assert not in_geometry(5, 5, holed)
    assert not in_geometry(1, 1, None)
    assert image_type(b"\xff\xd8\xff\xe0") == "image/jpeg"
    assert image_type(b"\x89PNG") == "image/png"
