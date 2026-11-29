"""ReleaseStore on the synthetic release (earthgrep.assessor.synthetic)."""

import sqlite3
import threading

import pytest

from earthgrep.assessor import synthetic
from earthgrep.assessor.store import Filters, ReleaseStore, contains, focus_box


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> ReleaseStore:
    folder = synthetic.build(tmp_path_factory.mktemp("release"))
    return ReleaseStore(folder / "assessor.sqlite")


def ids(items):
    return [i.id for i in items]


def test_open_reads_meta_towns_villages(store):
    assert store.release == "test-1"
    assert set(store.towns) == {1, 2}
    assert store.villages[1] == ["Eastville", "Westbury"]
    with pytest.raises(FileNotFoundError):
        ReleaseStore("/nonexistent/assessor.sqlite")


def test_suggest_exact_close_nearby(store):
    got = store.suggest("52 testing lane")
    assert set(ids(got[:2])) == {"P_1", "P_7"}
    assert got[0].match == "exact"
    got = store.suggest("52 tesitng lane")  # one typo
    assert got[0].id in {"P_1", "P_7"}
    assert got[0].match == "close"
    got = store.suggest("99 testing lane")  # the number does not exist: nearest numbers, marked nearby
    assert got
    assert all(g.match == "nearby" for g in got)
    assert got[0].id == "P_2"  # 60 is nearest to 99


def test_place_ranks_and_never_hides(store):
    got = store.suggest("52 testing ln, Southport")
    assert ids(got)[:2] == ["P_7", "P_1"]  # the place puts Southport first, Eastville stays in the list
    assert got[1].match == "close"
    got = store.suggest("52 testing lane eastville")
    assert ids(got)[:2] == ["P_1", "P_7"]
    got = store.suggest("52 testing lane, Harborside")  # an alias of Southport (meta.place_aliases)
    assert ids(got)[0] == "P_7"


def test_suggest_variants(store):
    assert ids(store.suggest("7 st example ave"))[0] == "P_3"
    assert ids(store.suggest("1090 rte 9z"))[0] == "P_4"  # second street name of "MAIN ST./RTE 9Z"
    assert ids(store.suggest("1090 Main Street (W.BURY.), Westbury"))[0] == "P_4"
    assert ids(store.suggest("12 mcsample"))[0] == "P_5"  # typeahead: no street type yet
    assert ids(store.suggest("446 harbor st unit u1"))[0] == "P_6"
    assert ids(store.suggest("9 phinneys path"))[0] == "P_8"
    assert ids(store.suggest("14 1st ave #3-B"))[0] == "P_10"
    assert ids(store.suggest("0 harbor st rear"))[0] == "P_9"


def test_suggest_empty_and_street_only(store):
    assert store.suggest("") == []
    assert store.suggest("Southport") == []  # only a place
    got = store.suggest("testing lane")
    assert got
    assert {g.match for g in got} == {"close"}


def test_at_point_in_polygon(store):
    p = store.parcel("P_1")
    assert [r["id"] for r in store.at(p["lon"], p["lat"])] == ["P_1"]
    assert store.at(10.0, 10.0) == []
    assert contains({"type": "MultiPolygon", "coordinates": [[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]]}, 0.5, 0.5)
    assert not contains({"type": "Point", "coordinates": [0, 0]}, 0, 0)


def test_changes_counts(store):
    total, likely, rows = store.changes(Filters())
    assert {r["parcel_id"] for r in rows} == {"P_1", "P_2", "P_3", "P_6", "P_8"}
    assert total == 5
    assert likely == 4
    assert rows[0]["parcel_id"] == "P_1"
    assert rows[-1]["parcel_id"] == "P_3"  # changed first by confidence, unsure last


@pytest.mark.parametrize(
    ("f", "want"),
    [
        (Filters(kinds=["pool"]), {"P_1", "P_8"}),
        (Filters(kinds=["outbuilding"]), {"P_2"}),
        (Filters(kinds=["outbuilding"], level="likely"), set()),  # P_2's shed is only possible
        (Filters(level="likely"), {"P_1", "P_2", "P_6", "P_8"}),
        (Filters(town_id=2), {"P_6", "P_8"}),
        (Filters(village="Westbury"), {"P_3"}),
        (Filters(min_area=500), {"P_2", "P_8"}),
        (Filters(max_area=300), {"P_3", "P_6"}),
        (Filters(only_ids={"P_1", "P_7"}), {"P_1"}),
        (Filters(except_ids={"P_1"}), {"P_2", "P_3", "P_6", "P_8"}),
        (Filters(only_ids=set()), set()),
    ],
)
def test_change_filters(store, f, want):
    _, _, rows = store.changes(f)
    assert {r["parcel_id"] for r in rows} == want


def test_a_list_of_one_kind_is_about_that_kind_only(store):
    """P_2 has a likely new building and a shed that is only possible: in a list of sheds it is an uncertain shed, with
    the shed's size and confidence."""
    shed = next(f for f in store.findings("P_2") if f["kind"] == "outbuilding")
    total, likely, rows = store.changes(Filters(kinds=["outbuilding"]))
    assert (total, likely) == (1, 0)
    assert rows[0]["status"] == "unsure"
    assert rows[0]["area_sqft"] == shed["area_sqft"]
    assert rows[0]["confidence"] == shed["confidence"]
    _, likely, rows = store.changes(Filters(kinds=["new_building"]))
    assert likely == 1
    house = next(f for f in store.findings("P_2") if f["kind"] == "new_building")
    assert rows[0]["area_sqft"] == house["area_sqft"]
    # size filters are about the asked kind as well
    assert store.changes(Filters(kinds=["outbuilding"], min_area=shed["area_sqft"] + 1))[0] == 0
    # without a kind: the likely findings count, not the possible shed
    row = next(r for r in store.changes(Filters())[2] if r["parcel_id"] == "P_2")
    assert row["area_sqft"] == house["area_sqft"]
    assert [f["kind"] for f in store.matching_findings(["P_2"], ["outbuilding"])["P_2"]] == ["outbuilding"]


def test_coverage(store):
    checked, spot, parcels = store.coverage(Filters())
    assert parcels == store.query("SELECT count(*) FROM parcel")[0][0]
    assert checked == store.query("SELECT count(*) FROM result WHERE status != 'not_checked'")[0][0]
    assert spot == 0
    assert 0 < checked < parcels
    assert store.coverage(Filters(town_id=1))[2] + store.coverage(Filters(town_id=2))[2] == parcels
    assert store.coverage(Filters(village="Nowhere")) == (0, 0, 0)
    assert store.coverage(Filters(town_id=1, kinds=["pool"])) == store.coverage(Filters(town_id=1))


def test_spot_checks_do_not_count_as_checked(tmp_path):
    """A property where only a building outline was looked at says nothing about pools: it is counted apart."""
    folder = synthetic.build(tmp_path / "spot")
    con = sqlite3.connect(folder / "assessor.sqlite")
    con.execute("UPDATE result SET method = 'only outlines' WHERE parcel_id = 'P_6'")
    con.commit()
    con.close()
    st = ReleaseStore(folder / "assessor.sqlite")
    before = ReleaseStore(synthetic.build(tmp_path / "whole") / "assessor.sqlite")
    c0, s0, n0 = before.coverage(Filters(town_id=2))
    assert st.coverage(Filters(town_id=2)) == (c0 - 1, s0 + 1, n0)
    assert (st.towns[2]["checked"], st.towns[2]["spot_checked"]) == (c0 - 1, 1)
    assert st.changes(Filters(kinds=["solar"]))[0] == before.changes(Filters(kinds=["solar"]))[0]  # still listed


def test_bbox_sort_and_paging(store):
    p = store.parcel("P_1")
    _, _, rows = store.changes(Filters(bbox=(p["min_lon"], p["min_lat"], p["max_lon"], p["max_lat"])))
    assert [r["parcel_id"] for r in rows] == ["P_1"]
    _, _, rows = store.changes(Filters(sort="size"))
    assert rows[0]["parcel_id"] == "P_2"  # 2,220 sq ft
    _, _, rows = store.changes(Filters(sort="address"))
    assert [r["town"] for r in rows] == sorted(r["town"] for r in rows)
    total, _, page = store.changes(Filters(), limit=2, offset=4)
    assert total == 5
    assert len(page) == 1
    assert len(list(store.iter_changes(Filters(), batch=2))) == 5


def test_findings_kinds_focus(store):
    fs = store.findings("P_2")
    assert [f["level"] for f in fs] == ["likely", "possible"]
    best = store.best_findings(["P_1", "P_2", "P_9"])
    assert set(best) == {"P_1", "P_2"}
    assert best["P_2"]["kind"] == "new_building"
    kinds = {k["kind"]: k["count"] for k in store.kinds()}
    assert kinds["pool"] == 2
    assert kinds["dock"] == 0
    assert len(kinds) == 11
    box = focus_box([[0.6, 0.6], [0.8, 0.8]])
    assert box == {"x": 0.52, "y": 0.52, "w": 0.36, "h": 0.36}
    assert focus_box(None) is None


def test_threads_share_one_store(store):
    out: list[str] = []

    def work() -> None:
        out.append(store.suggest("52 testing lane")[0].id)

    ts = [threading.Thread(target=work) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(out) == 8
    assert set(out) <= {"P_1", "P_7"}
