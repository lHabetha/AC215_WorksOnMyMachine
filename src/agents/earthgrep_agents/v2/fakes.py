"""Fakes for the v2 interfaces (contract P08): deterministic, offline, no keys. Used by unit tests, the scripted
model (P40a) and `make up` with EARTHGREP_FAKES=1.

- FakeSearch: earthgrep.search_v2.SearchV2 over random places in the bbox of the scope's US states;
- FakeChecker: labels by a hash of the place id (about a third yes), streams verdicts; with `chip_store` it also
  stores a synthetic outlined chip per place (so /api/v1/chips/{id} serves an image on the laptop stack); it is
  the PlaceImages of `look` too (synthetic chips);
- FakeChipSource: checker.ChipSource with synthetic outlined JPEG chips (for HaikuChecker tests);
- FakeMeter: books fixed costs per call into `calls` (LlmCall rows), no Anthropic;
- ListSink: keeps emitted events in a list;
- make_context(): a ToolContext wired to all of them and an InMemoryChatStore.
"""

import hashlib
import math
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import numpy as np

from earthgrep.agent_schemas import (
    LR_DIRECTION_DIM,
    CheckLabel,
    EventData,
    EventType,
    LlmCall,
    Seen,
)
from earthgrep.chats import ChatStore, InMemoryChatStore
from earthgrep.regions import us_states
from earthgrep.search_v2 import (
    Cell,
    ChangeRequest,
    ChangeResponse,
    ChangeSite,
    ChangeStats,
    LrFit,
    LrRequest,
    LrResponse,
    LrTimings,
    SampleRequest,
    SampleResponse,
    ScanRule,
    ScanStats,
    ScopeCreate,
    ScopeInfo,
    SearchV2Request,
    SearchV2Response,
    SiteV2,
    VectorsCellsRequest,
    scan_cells,
)
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import (
    CallContext,
    CheckItem,
    CheckRequest,
    CheckVerdict,
    OnVerdict,
    Reservation,
    ToolContext,
)

STATES = {s["id"]: s for s in us_states()}
FAKE_BUILD = "fake-v2"
CELLS_PER_STATE = 13_000_000  # every fake region is "Massachusetts-sized"


def _h(*parts: object) -> int:
    return int.from_bytes(hashlib.sha256(repr(parts).encode()).digest()[:8], "big")


class FakeSearch:
    """Implements SearchV2. Places are random but deterministic per (vector, regions); scopes live in memory."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.scopes: dict[str, ScopeInfo] = {}

    def _regions(self, regions: list[str], scope_id: str | None) -> list[str]:
        if scope_id and scope_id in self.scopes:
            regions = self.scopes[scope_id].regions
        return [r for r in regions if r in STATES] or ["US-MA"]

    def _sites(self, key: object, regions: list[str], k: int, cells: bool, top: float) -> list[SiteV2]:
        rng = np.random.default_rng(_h(key) % 2**32)
        out = []
        for i in range(k):
            st = STATES[regions[i % len(regions)]]
            w, s, e, n = st["bbox"]
            lon, lat = float(rng.uniform(w, e)), float(rng.uniform(s, n))
            sc = round(top - 0.002 * i, 4)
            best = [
                Cell(cell_id=_h(key, i, j) >> 8, lon=lon + 0.0004 * j, lat=lat, score=round(sc - 0.01 * j, 4))
                for j in range(int(rng.integers(1, 11)))
            ]
            out.append(
                SiteV2(
                    site_id=f"fake-{_h(key, i) % 10**8}",
                    lon=lon,
                    lat=lat,
                    similarity=sc,
                    cell_count=len(best) * 5,
                    area_m2=len(best) * 8000.0,
                    region=st["id"],
                    bbox=(lon - 0.003, lat - 0.002, lon + 0.003, lat + 0.002),
                    cells=best if cells else None,
                )
            )
        return out

    def _stats(self, regions: list[str], scope_id: str | None, rule: ScanRule | None) -> ScanStats:
        in_scope = self.scopes[scope_id].cells if scope_id in self.scopes else CELLS_PER_STATE * len(regions)
        scanned = scan_cells(rule or ScanRule.base, in_scope)
        return ScanStats(
            layer="l40-2025", mode="clusters", scan_rule=rule, regions=regions, scope_id=scope_id,
            cells_in_scope=in_scope, cells_scanned=scanned, clusters_probed=40, ms=round(scanned / 20e6 * 1e3, 1),
            build_id=FAKE_BUILD,
        )  # fmt: skip

    async def search(self, req: SearchV2Request) -> SearchV2Response:
        self.calls.append(("search", req))
        regions = self._regions(req.regions, req.scope_id)
        sites = self._sites((tuple(req.vector), tuple(regions)), regions, req.k_sites, req.return_cells, 0.93)
        return SearchV2Response(sites=sites, stats=self._stats(regions, req.scope_id, req.scan_rule))

    async def vector_cells(self, req: VectorsCellsRequest) -> dict[str, Any]:
        self.calls.append(("vectors", req))
        items = []
        for it in [*req.points, *req.polygons]:
            v = np.random.default_rng(_h(it["id"]) % 2**32).normal(size=64)
            v = (v / np.linalg.norm(v)).tolist()
            n = 1 if "lon" in it else req.cells_per_item
            lon, lat = it.get("lon", -71.0), it.get("lat", 42.0)
            cells = [
                {"cell_id": _h(it["id"], j) >> 8, "lon": lon, "lat": lat, "score": 0.9, "vector": v} for j in range(n)
            ]
            items.append(
                {"id": it["id"], "lon": lon, "lat": lat, "n_cells": n, "vector": v, "valid": True, "cells": cells}
            )
        return {"items": items, "layer": req.layer or "l40-2025", "stats": {}}

    async def sample(self, req: SampleRequest) -> SampleResponse:
        self.calls.append(("sample", req))
        regions = self._regions(req.regions, req.scope_id)
        rng = np.random.default_rng(req.seed)
        st = STATES[regions[0]]
        w, s, e, n = st["bbox"]
        cells = [
            Cell(cell_id=int(rng.integers(1, 2**62)), lon=float(rng.uniform(w, e)), lat=float(rng.uniform(s, n)))
            for _ in range(min(req.n, 2000))  # a fake needs no 20,000
        ]
        return SampleResponse(cells=cells, cells_in_scope=CELLS_PER_STATE * len(regions), ms=5.0)

    async def create_scope(self, req: ScopeCreate) -> ScopeInfo:
        self.calls.append(("create_scope", req))
        coords = np.array(_ring(req.geometry))
        w, s = coords.min(axis=0).tolist()
        e, n = coords.max(axis=0).tolist()
        lat0 = math.radians((s + n) / 2)
        area = abs(e - w) * 111.32 * math.cos(lat0) * abs(n - s) * 110.57
        regions = [k for k, st in STATES.items() if _overlaps(st["bbox"], (w, s, e, n))]
        info = ScopeInfo(
            scope_id=f"sc-{uuid.uuid4().hex[:10]}", layer=req.layer or "l40-2025", name=req.name,
            cells=max(1, int(area * 625)), regions=regions, area_km2=round(area, 1), coverage=1.0, bbox=(w, s, e, n),
        )  # fmt: skip
        self.scopes[info.scope_id] = info
        return info

    async def get_scope(self, scope_id: str) -> ScopeInfo | None:
        return self.scopes.get(scope_id)

    async def lr(self, req: LrRequest) -> LrResponse:
        self.calls.append(("lr", req))
        regions = self._regions(req.regions, req.scope_id)
        key = (tuple(req.anchor), len(req.places), tuple(regions))
        sites = self._sites(key, regions, req.k_sites, req.return_cells, 0.97) if req.scan else []
        pos = sum(p.y == 1 for p in req.places)
        fit = LrFit(
            gamma=1.0, b=-0.5, c=1.0, positives=pos, negatives=len(req.places) - pos, background=req.background.n
        )
        return LrResponse(
            sites=sites, direction=[*req.anchor, -0.5][:LR_DIRECTION_DIM], fit=fit,
            stats=self._stats(regions, req.scope_id, ScanRule.lr),
            timings=LrTimings(read_ms=40.0, fit_ms=300.0, scan_ms=1500.0, total_ms=1840.0),
        )  # fmt: skip

    async def change(self, req: ChangeRequest) -> ChangeResponse:
        self.calls.append(("change", req))
        regions = self._regions(req.regions, req.scope_id)
        key = (tuple(req.vector), req.layer_from, req.layer_to, req.direction, tuple(regions), len(req.conditions))
        sites = [
            ChangeSite(
                **s.model_dump(include={"site_id", "lon", "lat", "cell_count", "area_m2", "region", "bbox", "cells"}),
                change=round(0.5 - 0.002 * i, 4), score_from=0.2, score_to=round(0.7 - 0.002 * i, 4),
                conditions=[0.6] * len(req.conditions),
            )
            for i, s in enumerate(self._sites(key, regions, req.k_sites, req.return_cells, 0.5))
        ]  # fmt: skip
        stats = ChangeStats(
            layer_from=req.layer_from, layer_to=req.layer_to, direction=req.direction, mode="store", exact=True,
            regions=regions, cells_scanned=CELLS_PER_STATE * len(regions) // 4, ms=800.0,
        )  # fmt: skip
        return ChangeResponse(sites=sites, stats=stats)


def _ring(g: dict[str, Any]) -> list[list[float]]:
    rings = g["coordinates"] if g["type"] == "Polygon" else [r for poly in g["coordinates"] for r in poly]
    return [pt for ring in rings for pt in ring]


def _overlaps(a: Any, b: Any) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def fake_chip(
    lon: float, lat: float, geometry: dict[str, Any] | None, size_m: float, px: int = 256, year: int | None = None
) -> dict[str, Any]:
    """A synthetic outlined chip (green-grey noise, the place in yellow), deterministic per place, size and year;
    taken 2023-07-01, or 1 July of `year`."""
    from earthgrep_tools.models import Chip, encode_rgb
    from earthgrep_tools.overlay import draw_outline, effective_gsd_m

    seed = _h(round(lon, 6), round(lat, 6), round(size_m, 1), px, *(() if year is None else (year,)))
    rng = np.random.default_rng(seed % 2**32)
    base = np.array([90 + seed % 40, 110 + seed % 30, 80], dtype=np.int16)
    rgb = np.clip(base + rng.integers(-25, 25, size=(px, px, 3)), 0, 255).astype(np.uint8)
    chip = Chip(
        chip_id=f"fakev2{seed % 16**10:010x}", lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px,
        png_bytes=encode_rgb(rgb), source="fake", native_gsd_m=0.6, coverage=1.0, attribution="fake imagery",
    )  # fmt: skip
    taken = f"{year}-07-01" if year else "2023-07-01"
    meta = chip.model_dump(exclude={"png_bytes"}) | {"captured": taken, "effective_gsd_m": effective_gsd_m(chip)}
    return meta | {"image_bytes": draw_outline(chip.png_bytes or b"", chip, geometry)}


class FakeChipSource:
    """checker.ChipSource on synthetic chips; `fail` = places (lon, lat) without imagery, or (lon, lat, year) without
    imagery of that year. Keeps no chips itself; `years` lists the year asked for per request."""

    stores_chips = False

    def __init__(self, fail: set[tuple[float, ...]] | None = None, coverage: float = 1.0) -> None:
        self.fail, self.coverage = fail or set(), coverage
        self.requests: list[tuple[float, float, float]] = []
        self.years: list[int | None] = []

    async def outlined_chip(
        self, lon: float, lat: float, geometry: dict[str, Any] | None, size_m: float, px: int, year: int | None = None
    ) -> dict[str, Any]:
        from earthgrep_agents.backends import ChipUnavailable

        self.requests.append((lon, lat, size_m))
        self.years.append(year)
        if (lon, lat) in self.fail or (year is not None and (lon, lat, year) in self.fail):
            raise ChipUnavailable("no aerial image here (fake)")
        return fake_chip(lon, lat, geometry, size_m, px, year) | {"coverage": self.coverage}


FAKE_LABELS = [CheckLabel.sure_yes, CheckLabel.likely_yes, CheckLabel.unsure, CheckLabel.likely_no, CheckLabel.sure_no]


class FakeChecker:
    """Implements Checker. The label depends only on where the place is (deterministic across runs: place ids are
    random uuids, the fake places' coordinates are seeded), weights ~1/3 yes."""

    def __init__(self, fail_every: int = 0, chip_store: Callable[[str, bytes], Awaitable[None]] | None = None) -> None:
        self.fail_every = fail_every
        self.chip_store = chip_store  # e.g. earthgrep.jobs.store_chip bound to Redis: the app then shows the chips
        self.requests: list[CheckRequest] = []

    async def check(
        self, call: CallContext, req: CheckRequest, on_verdict: OnVerdict | None = None
    ) -> list[CheckVerdict]:
        self.requests.append(req)
        out = []
        for it in req.items:
            h = _h(round(it.lon, 6), round(it.lat, 6))
            if self.fail_every and h % self.fail_every == 0:
                v = CheckVerdict(place_id=it.place_id, label=None, error="no image here (fake)")
            else:
                lab = FAKE_LABELS[h % 5]
                chip_id = f"fakechip{h % 10**8}"
                if self.chip_store is not None:
                    chip = fake_chip(it.lon, it.lat, it.geometry, it.size_m or 600.0)
                    chip_id = str(chip["chip_id"])
                    await self.chip_store(chip_id, chip["image_bytes"])
                v = CheckVerdict(
                    place_id=it.place_id, label=lab, raw_label=lab, reason=f"fake verdict {lab.value}",
                    instead="a park" if lab is CheckLabel.sure_no else None, seen=Seen.clear,
                    chip_id=chip_id, ms=5,
                )  # fmt: skip
            if on_verdict is not None:
                await on_verdict(v)
            out.append(v)
        return out

    async def chip(self, item: CheckItem, size_m: float, px: int, year: int | None = None) -> dict[str, Any]:
        """api.PlaceImages: a synthetic outlined chip (no imagery where `fail_every` makes the check fail)."""
        from earthgrep_agents.backends import ChipUnavailable

        if self.fail_every and _h(round(item.lon, 6), round(item.lat, 6)) % self.fail_every == 0:
            raise ChipUnavailable("no image here (fake)")
        chip = fake_chip(item.lon, item.lat, item.geometry, size_m, px, year)
        if self.chip_store is not None:
            await self.chip_store(str(chip["chip_id"]), chip["image_bytes"])
        return chip


class FakeMeter:
    """Implements Meter without Anthropic: every call costs `usd_per_call` and books an LlmCall row in `calls`.
    create() returns `responses.pop(0)` when given (scripted model), else a stub."""

    def __init__(self, usd_per_call: float = 0.01, responses: list[Any] | None = None) -> None:
        self.usd_per_call = usd_per_call
        self.responses = list(responses or [])
        self.calls: list[LlmCall] = []

    async def reserve(self, call: CallContext, estimate_usd: float) -> Reservation:
        return Reservation(id=uuid.uuid4().hex, usd=estimate_usd)

    async def settle(self, res: Reservation, call: CallContext, response: Any, ms: int) -> LlmCall:
        row = LlmCall(
            anthropic_id=f"msg_fake_{uuid.uuid4().hex}", job_id=call.job_id, user_id=call.user_id,
            chat_id=call.chat_id, message_id=call.message_id, search_id=call.search_id, step_id=call.step_id,
            purpose=call.purpose, model="fake", input_tokens=100, output_tokens=20, price_version="fake",
            usd=self.usd_per_call, ms=ms, created_at=datetime.now(UTC),
        )  # fmt: skip
        self.calls.append(row)
        return row

    async def create(self, call: CallContext, **params: Any) -> Any:
        res = await self.reserve(call, self.usd_per_call)
        response = self.responses.pop(0) if self.responses else {"content": [], "stop_reason": "end_turn"}
        await self.settle(res, call, response, 1)
        return response

    @asynccontextmanager
    async def stream(self, call: CallContext, **params: Any) -> AsyncGenerator[Any]:
        yield await self.create(call, **params)

    async def message_usd(self, message_id: UUID) -> float:
        return round(sum(c.usd for c in self.calls if c.message_id == message_id), 6)


class ListSink:
    """Implements EventSink: events in order, seq from 1."""

    def __init__(self) -> None:
        self.events: list[tuple[int, EventType, EventData]] = []

    async def emit(self, type: EventType, data: EventData) -> int:
        self.events.append((len(self.events) + 1, type, data))
        return len(self.events)

    def of(self, type: EventType) -> list[EventData]:
        return [d for _, t, d in self.events if t == type]


async def make_context(
    store: ChatStore | None = None, settings: AgentSettings | None = None, user_id: str = "u-test"
) -> ToolContext:
    """A ToolContext on fakes with a fresh chat (no search yet)."""
    store = store or InMemoryChatStore()
    chat = await store.create_chat(user_id, title="test")
    checker = FakeChecker()
    return ToolContext(
        job_id=uuid.uuid4().hex, user_id=user_id, chat_id=chat.id, message_id=uuid.uuid4(), store=store,
        search=FakeSearch(), checker=checker, meter=FakeMeter(), events=ListSink(),
        settings=settings or AgentSettings(_env_file=None), run_id="test-run", images=checker,
    )  # fmt: skip
