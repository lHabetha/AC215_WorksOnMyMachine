"""The agents a chat can talk to (v2/agents.py): prompts, tool sets, the Massachusetts area (G8) and its tools."""

import pytest

from earthgrep.agent_schemas import AgentName, ConceptCard, Gate, Resolution, ToolStatus
from earthgrep_agents.v2 import gates as g
from earthgrep_agents.v2.agents import MassachusettsPolygon, agent_of, registry_for
from earthgrep_agents.v2.api import ToolResult
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.prompting import prompt_files, system_prompt
from earthgrep_agents.v2.schemas import MassgisLookIn, ParcelInfoIn, SetPolygonOut, SetScopeIn
from earthgrep_agents.v2.tools.massgis_look import MassgisLookTool
from earthgrep_agents.v2.tools.parcel_info import ParcelInfoTool
from earthgrep_tools import Chip, massgis


def _scope(regions: list[str]) -> SetScopeIn:
    card = ConceptCard(label="Swimming pool", features=["blue water", "rectangle"], look_alikes=["tarp"])
    return SetScopeIn(search_id="new", title="Pools", user_words="pools", regions=regions,
                      resolution_m=Resolution.m40, concept_card=card, visible=True, visible_reason="ok")  # fmt: skip


def test_agent_of_reads_meta_and_falls_back() -> None:
    assert agent_of("massachusetts") is AgentName.massachusetts
    assert agent_of(None) is AgentName.default
    assert agent_of("mars") is AgentName.default


def test_prompts_and_tools_per_agent() -> None:
    assert "Massachusetts agent" not in system_prompt(AgentName.default)
    ma = system_prompt(AgentName.massachusetts)
    assert ma.startswith(system_prompt(AgentName.default))
    assert "Massachusetts agent" in ma
    assert any(p.name == "massachusetts.md" for p in prompt_files())  # in the prompt version hash
    default, mass = registry_for(AgentName.default).names(), registry_for(AgentName.massachusetts).names()
    assert "massgis_look" not in default
    assert "parcel_info" not in default
    assert {"massgis_look", "parcel_info", "set_scope", "search", "look"} <= set(mass)
    assert isinstance(registry_for(AgentName.massachusetts).get("set_polygon"), MassachusettsPolygon)


@pytest.mark.parametrize(
    ("regions", "refused"),
    [(["Massachusetts"], False), (["MA"], False), (["New England"], True), (["US"], True), (["Cape Cod"], False)],
)
async def test_g8_keeps_the_massachusetts_agent_in_massachusetts(regions: list[str], refused: bool) -> None:
    ctx = await make_context()
    ctx.agent = AgentName.massachusetts
    v, _ = await g.run_gates(ctx, "set_scope", _scope(regions))
    assert (v is not None and v.gate is Gate.G8) is refused
    ctx.agent = AgentName.default
    v, _ = await g.run_gates(ctx, "set_scope", _scope(regions))
    assert v is None or v.gate is not Gate.G8


async def test_polygon_outside_massachusetts_is_refused() -> None:
    from earthgrep_agents.v2.tools.set_scope import SetScopeTool

    ctx = await make_context()
    res = await SetScopeTool().run(ctx, _scope(["Rhode Island"]))  # a scope outside MA, as a polygon would leave

    class Inner:
        name, input_model, output_model = "set_polygon", SetScopeIn, SetPolygonOut

        async def run(self, ctx: object, inp: object) -> ToolResult:
            out = SetPolygonOut(status=ToolStatus.ok, next="ok", budget=await ctx.budget(), search_id="s1")  # type: ignore[attr-defined]
            return ToolResult(output=out, summary="ok", search_id=res.search_id)

    out = await MassachusettsPolygon(Inner()).run(ctx, _scope(["x"]))
    assert out.output.status is ToolStatus.refused
    assert out.output.gate is Gate.G8
    res2 = await SetScopeTool().run(ctx, _scope(["Massachusetts"]).model_copy(update={"search_id": "s1"}))
    assert res2.output.status is ToolStatus.ok
    ok = await MassachusettsPolygon(Inner()).run(ctx, _scope(["x"]))
    assert ok.output.status is ToolStatus.ok


def _chip(year: int, ok: bool = True) -> Chip:
    png = b"\x89PNG\r\n\x1a\n fake" if ok else None
    return Chip(chip_id=f"c{year}", lon=-70.07, lat=41.69, size_m=120, px=768, gsd_m=0.16, png_bytes=png,
                source="massgis", native_gsd_m=0.15, reason=None if ok else "massgis: no photo")  # fmt: skip


async def test_massgis_look_sends_one_image_per_point_and_year(monkeypatch: pytest.MonkeyPatch) -> None:
    async def chip(lon: float, lat: float, year: int, **kw: object) -> Chip:
        return _chip(year, ok=year != 2005)

    monkeypatch.setattr(massgis, "massgis_chip", chip)
    ctx = await make_context()
    inp = MassgisLookIn.model_validate({"points": [{"lon": -70.07, "lat": 41.69, "label": "740 Main St"}],
                                        "years": [2025, 2019, 2005]})  # fmt: skip
    res = await MassgisLookTool().run(ctx, inp)
    out = res.output
    assert out.status is ToolStatus.ok
    assert [(i.year, i.image) for i in out.images] == [(2025, 1), (2019, 2), (2005, None)]
    assert out.images[2].error == "massgis: no photo"
    assert [b["type"] for b in res.blocks] == ["text", "image", "text", "image"]
    assert "740 Main St · MassGIS aerial 2025" in res.blocks[0]["text"]
    assert ctx.look_images == 2


async def test_parcel_info_never_returns_owner_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    async def parcel_at(lon: float, lat: float, ctx: object = None) -> list[dict[str, object]]:
        return [{"LOC_ID": "M_1", "BLD_AREA": 2660, "RES_AREA": 2660}] if lat > 41.5 else []

    monkeypatch.setattr(massgis, "parcel_at", parcel_at)
    ctx = await make_context()
    inp = ParcelInfoIn.model_validate({"points": [{"lon": -70.07, "lat": 41.69}, {"lon": -70.0, "lat": 41.2}]})
    out = (await ParcelInfoTool().run(ctx, inp)).output
    assert out.status is ToolStatus.ok
    assert out.found[0].parcels == [{"LOC_ID": "M_1", "BLD_AREA": 2660, "RES_AREA": 2660}]
    assert out.found[1].error
    assert not {"OWNER1", "OWN_ADDR", "OWN_CITY"} & set(massgis.PARCEL_FIELDS)


def test_flights() -> None:
    assert massgis.flight(2025).service == "Massachusetts_Aerial_Imagery_2025"
    assert massgis.flight(2014).label == "2013/14"
    assert massgis.flight(2010).year == 2008
    assert massgis.flight(1995).label == "1990s"
    assert massgis.in_massachusetts(-70.07, 41.69)
    assert not massgis.in_massachusetts(2.35, 48.85)


async def test_massgis_chip_outside_massachusetts_has_a_reason() -> None:
    c = await massgis.massgis_chip(2.35, 48.85, 2025)
    assert not c.ok
    assert "outside Massachusetts" in (c.reason or "")


@pytest.mark.network
async def test_massgis_live_chip_and_parcel() -> None:
    c = await massgis.massgis_chip(-70.0726, 41.6868, 2023, size_m=120, px=512)
    assert c.ok
    assert c.coverage > 0.9
    parcels = await massgis.parcel_at(-70.0726, 41.6868)
    assert parcels
    assert "OWNER1" not in parcels[0]


async def test_massgis_tools_run_in_a_new_chat_and_refuse_cleanly() -> None:
    """Found on dev 26 Nov: G1 refused parcel_info in a chat without a search, and the refusal crashed the message
    (the output models have no search_id)."""
    ctx = await make_context()
    ctx.agent = AgentName.massachusetts
    point = {"lon": -70.07, "lat": 41.69}
    for name, inp in [("parcel_info", ParcelInfoIn(points=[point])), ("massgis_look", MassgisLookIn(points=[point]))]:
        assert await g.run_gates(ctx, name, inp) == (None, [])
        refusal = g.GateVerdict(gate=Gate.G7, refuse=True, message="wrapping up", next="Write the final message.")
        res = await g.refusal_result(ctx, name, inp, refusal)
        assert res.output.status is ToolStatus.refused


def test_parcel_info_takes_points_or_addresses() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ParcelInfoIn()
    inp = ParcelInfoIn(addresses=[{"street": "740 Main Street", "town": "Harwich"}])
    assert inp.points == []
    assert massgis.site_addr("740 Main Street.") == "740 MAIN ST"
    assert massgis.site_addr("12 o'brien road") == "12 O'BRIEN RD"


async def test_parcel_info_by_address(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(street: str, town: str, ctx: object = None) -> list[dict]:
        if town != "Harwich":
            return []
        return [{"SITE_ADDR": "740 MAIN ST", "CITY": "HARWICH", "YEAR_BUILT": 1731, "lon": -70.0723, "lat": 41.6866}]

    monkeypatch.setattr(massgis, "parcel_by_address", fake)
    ctx = await make_context()
    inp = ParcelInfoIn(
        addresses=[{"street": "740 Main St", "town": "Harwich"}, {"street": "1 Elm St", "town": "Nowhere"}]
    )
    res = await ParcelInfoTool().run(ctx, inp)
    hit, miss = res.output.found
    assert (hit.lon, hit.lat, hit.address) == (-70.0723, 41.6866, "740 MAIN ST, HARWICH")
    assert hit.parcels == [{"SITE_ADDR": "740 MAIN ST", "CITY": "HARWICH", "YEAR_BUILT": 1731}]
    assert miss.error
    assert miss.lon is None
    assert res.output.status is ToolStatus.ok


@pytest.mark.network
async def test_parcel_by_address_live() -> None:
    found = await massgis.parcel_by_address("740 Main Street", "Harwich")
    assert found
    assert found[0]["SITE_ADDR"] == "740 MAIN ST"
    assert abs(found[0]["lon"] + 70.072) < 0.01
    assert not any(k.startswith("OWN") for k in found[0])


async def test_massgis_look_reads_the_search_box_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """The original JP2 from the search box NVMe where it has the year; the web tiles for the rest (2008: MrSID, not
    on the box; 2019: not copied yet = 404 -> None; 2023: the box failed)."""
    import base64

    from earthgrep.search_v2 import MassgisChipResponse
    from earthgrep_agents.backends import SearchError

    asked: list[int] = []

    async def box(req: object) -> MassgisChipResponse | None:
        year = req.year
        asked.append(year)
        if year == 2023:
            raise SearchError("search service answered 503", 503)
        if year != 2025:
            return None
        return MassgisChipResponse(jpeg_b64=base64.b64encode(b"\xff\xd8\xffjpeg").decode(), year=2025,
                                   set="coq2025_jp2", crs="EPSG:6348", m_per_px=0.156, native_m_per_px=0.075,
                                   size_m=120)  # fmt: skip

    async def web(lon: float, lat: float, year: int, **kw: object) -> Chip:
        return _chip(year, ok=True)

    monkeypatch.setattr(massgis, "massgis_chip", web)
    ctx = await make_context()
    monkeypatch.setattr(ctx.search, "massgis_chip", box, raising=False)
    inp = MassgisLookIn.model_validate({"points": [{"lon": -70.07, "lat": 41.69}], "years": [2025, 2023, 2019, 2008]})
    out = (await MassgisLookTool().run(ctx, inp)).output
    assert [(i.year, i.source) for i in out.images] == [(2025, "original"), (2023, "web"), (2019, "web"),
                                                        (2008, "web")]  # fmt: skip
    assert out.images[0].m_per_px == 0.156
    assert sorted(asked) == [2019, 2023, 2025]  # 2008 is never asked: the box cannot read MrSID
