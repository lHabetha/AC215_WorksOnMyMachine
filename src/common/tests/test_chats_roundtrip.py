"""More ChatStore checks (P11), run for every store in conftest.STORE_FACTORIES: full records round-trip (jsonb,
arrays, enums), paging, unknown ids, and (Postgres only) handles under concurrency."""

import asyncio
import importlib.util
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from earthgrep import agent_schemas as a
from earthgrep.chats import StoreError, utcnow

# the suite's helpers (src/common/tests/test_chats.py; test modules are not importable under --import-mode=importlib)
_suite = Path(__file__).with_name("test_chats.py")
_spec = importlib.util.spec_from_file_location("_chat_suite", _suite)
assert _spec is not None
assert _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
chat_with_search, label, place, scope = _mod.chat_with_search, _mod.label, _mod.place, _mod.scope

POLYGON = {"type": "Polygon", "coordinates": [[[-70.0, 41.5], [-69.9, 41.5], [-69.9, 41.6], [-70.0, 41.5]]]}


async def test_full_records_round_trip(store: Any) -> None:
    chat = await store.create_chat("u1", title="Parks")
    card = a.ConceptCard(label="golf course", features=["fairways", "greens"], look_alikes=["park"], volatile=False)
    s = await store.open_search(chat.id, "Golf", concept_card=card)
    assert (await store.get_search(s.id)).concept_card == card
    sc = scope(s.id).model_copy(
        update={"kind": "polygon", "polygon": POLYGON, "recipe": {"strategy": "osm_admin"}, "coverage": 0.9}
    )
    assert await store.add_scope(sc) == sc
    assert await store.get_scope(sc.id) == sc
    s = await store.update_search(s.id, scope_id=sc.id, expected_results=40, search_possible=True)
    assert (await store.get_search(s.id)) == s
    p = place(s.id, origin="example").model_copy(
        update={
            "source": a.ExampleSource.osm,
            "name": "Old Course",
            "ref": "way/1",
            "geometry": POLYGON,
            "area_m2": 5e5,
            "best_cells": [a.BestCell(cell_id=2**40 + 7, score=0.8, lon=-70.0, lat=41.5)],
            "accepted": True,
        }
    )
    await store.add_places([p])
    assert await store.get_places(s.id) == [p]
    lr = a.LrInfo(gamma=1.0, c=0.5, positives=8, negatives=3, background=20_000, thin_negatives=True)
    rnd = a.Round(
        id=a.new_id(), search_id=s.id, n=1, type=a.SearchType.refine, scope_id=sc.id, resolution_m=a.Resolution.m320,
        potential_results=500, direction=[0.1] * 65, fingerprint="f", example_ids=[p.id], lr=lr, ms_search=12.5,
        cells_in_scope=27_000_000_000, created_at=utcnow(),
    )  # fmt: skip
    await store.add_round(rnd, [a.Result(round_id=rnd.id, place_id=p.id, rank=1, score=-0.25)])
    assert await store.list_rounds(s.id) == [rnd]
    lab = label(s.id, p.id, "likely_no", "user").model_copy(
        update={"raw_label": a.CheckLabel.sure_no, "seen": None, "round_id": rnd.id, "reason": "a park"}
    )
    await store.add_labels([lab])
    assert await store.labels_for_search(s.id) == [lab]


async def test_list_chats_paging_and_unknown_ids(store: Any) -> None:
    for i in range(4):
        await store.create_chat("u1", title=f"c{i}")
    page = await store.list_chats("u1", limit=2)
    assert [c.title for c in page] == ["c3", "c2"]
    rest = await store.list_chats("u1", before=page[-1].updated_at)
    assert [c.title for c in rest] == ["c1", "c0"]
    assert await store.list_chats("u1", before=utcnow() - timedelta(days=1)) == []
    missing = a.new_id()
    assert await store.get_search(missing) is None
    assert await store.get_step(missing) is None
    with pytest.raises(StoreError):
        await store.update_message(missing, text="x")
    with pytest.raises(StoreError):
        await store.set_active_search(missing, None)
    with pytest.raises(StoreError):
        await store.open_search(missing, "x")
    chat, s = await chat_with_search(store)
    with pytest.raises(StoreError):
        await store.add_places([place(missing)])  # unknown search
    with pytest.raises(StoreError):
        await store.add_labels([label(s.id, missing)])  # unknown place
    other, _ = await chat_with_search(store)
    with pytest.raises(StoreError):
        await store.set_active_search(other.id, s.id)  # search of another chat
    assert await store.create_chat("u1", chat_id=chat.id) == await store.get_chat(chat.id, "u1")  # idempotent


async def test_round_needs_own_places(store: Any) -> None:
    chat, s1 = await chat_with_search(store)
    s2 = await store.open_search(chat.id, "Other")
    sc = await store.add_scope(scope(s1.id))
    foreign = place(s2.id)
    await store.add_places([foreign])
    rnd = a.Round(
        id=a.new_id(), search_id=s1.id, n=1, type=a.SearchType.initial, scope_id=sc.id, resolution_m=a.Resolution.m40,
        potential_results=100, direction=[0.125] * 64, fingerprint="f", created_at=utcnow(),
    )  # fmt: skip
    with pytest.raises(StoreError):
        await store.add_round(rnd, [a.Result(round_id=rnd.id, place_id=foreign.id, rank=1, score=0.5)])
    assert await store.list_rounds(s1.id) == []  # nothing half-written


@pytest.mark.postgres
async def test_concurrent_open_search_gets_distinct_handles(store: Any, store_kind: str) -> None:
    if store_kind != "postgres":
        pytest.skip("concurrency matters across connections")
    chat = await store.create_chat("u1")
    opened = await asyncio.gather(*(store.open_search(chat.id, f"s{i}") for i in range(5)))
    assert sorted(s.handle for s in opened) == ["s1", "s2", "s3", "s4", "s5"]
