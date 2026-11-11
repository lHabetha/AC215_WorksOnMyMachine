"""E3 driver: the resampled chip source and the summary (no network, no Anthropic)."""

import io
from typing import Any

from PIL import Image

from earthgrep_agents.v2.evals import check_calibration as e3


def test_resampled_chip(monkeypatch: Any) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 200, 30)).save(buf, "JPEG")

    async def chip(self: object, lon: float, lat: float, g: object, size_m: float, px: int) -> dict[str, Any]:
        return {"chip_id": "c1", "image_bytes": buf.getvalue(), "source": "naip", "native_gsd_m": 0.6,
                "effective_gsd_m": 1.6, "gsd_m": 1.6}  # fmt: skip

    monkeypatch.setattr(e3.ToolsChipSource, "outlined_chip", chip)
    import asyncio

    same = asyncio.run(e3.ResampledChips(None).outlined_chip(0, 0, None, 800, 512))
    assert same["chip_id"] == "c1"
    ten = asyncio.run(e3.ResampledChips(10.0).outlined_chip(0, 0, None, 800, 512))
    assert ten["source"] == "sentinel2"
    assert ten["effective_gsd_m"] == 10.0
    assert ten["chip_id"] == "c1-10m"
    assert Image.open(io.BytesIO(ten["image_bytes"])).size == (512, 512)
    two = asyncio.run(e3.ResampledChips(2.0).outlined_chip(0, 0, None, 2000, 512))
    assert two["source"] == "aerial"
    assert two["effective_gsd_m"] == 2000 / 512  # the chip pixel is coarser than 2 m here


def test_summary() -> None:
    rows = [
        {"level": "naip", "real": True, "label": "sure_yes", "raw_label": "sure_yes", "cap_reason": None},
        {"level": "naip", "real": False, "label": "likely_yes", "raw_label": "sure_yes", "cap_reason": "coarse"},
        {"level": "naip", "real": True, "label": None, "raw_label": None, "cap_reason": None},
        {"level": "naip", "real": False, "label": "sure_no", "raw_label": "sure_no", "cap_reason": None},
    ]
    s = e3.summarize(rows)["naip"]
    assert s["items"] == 4
    assert s["unchecked"] == 1
    assert s["capped"] == 1
    assert s["precision_yes"] == 0.5
    assert s["recall_yes"] == 1.0
    assert s["labels"]["sure_yes"] == {"n": 1, "share_real": 1.0, "raw_n": 2, "raw_share_real": 0.5}


def test_points_drop_the_outline_and_eu_concepts_have_cards() -> None:
    import uuid

    from earthgrep_agents.v2.api import CheckItem

    g = {"type": "Point", "coordinates": [1.0, 49.0]}
    items = [(CheckItem(place_id=uuid.uuid4(), lon=1.0, lat=49.0, geometry=g), True)]
    ((pt, real),) = e3.as_points(items)
    assert pt.geometry is None
    assert (pt.lon, pt.lat, real) == (1.0, 49.0, True)
    assert pt.place_id != items[0][0].place_id
    names = {c.name for c in e3.CONCEPTS}
    assert {"nuclear_fr", "military_fr"} <= names
    assert all(c.card.typical_size_m for c in e3.CONCEPTS if c.region == "FR")
