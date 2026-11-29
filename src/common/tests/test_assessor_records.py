"""record_check: careful words, never a claim that an item is or is not on the record."""

import pytest

from earthgrep.assessor.records import Record, record_check


def test_no_record():
    assert record_check("pool", None)[0] == "unknown"
    assert record_check("pool", Record(fy=2027, records=0))[0] == "unknown"


def test_record_older_than_first_photo():
    check, text = record_check("pool", Record(fy=2022, other_val=0))
    assert check == "unknown"
    assert "FY2022" in text
    assert "older than the 2023 photo" in text


def test_record_between_the_photos():
    check, text = record_check("pool", Record(fy=2026, other_val=0))
    assert check == "unknown"
    assert "FY2026" in text
    assert "1 January 2025" in text
    check, _ = record_check("new_building", Record(fy=2026, year_built=2024, bldg_val=1))
    assert check == "maybe_recorded"


@pytest.mark.parametrize(
    ("kind", "record", "check"),
    [
        ("new_building", Record(fy=2027, year_built=2024, bldg_val=500_000), "maybe_recorded"),
        ("new_building", Record(fy=2027, year_built=1972, bldg_val=500_000), "maybe_missing"),
        ("new_building", Record(fy=2027, year_built=None, bldg_val=0), "maybe_missing"),
        ("new_building", Record(fy=2027, year_built=0, bldg_val=10), "unknown"),  # 0 = unknown year
        ("site_work", Record(fy=2027, year_built=9999, bldg_val=0), "maybe_missing"),
        ("demolition", Record(fy=2027, bldg_val=0), "maybe_recorded"),
        ("demolition", Record(fy=2027, bldg_val=300_000), "unknown"),
        ("pool", Record(fy=2027, other_val=0), "maybe_missing"),
        ("pool", Record(fy=2027, other_val=12_300), "unknown"),
        ("deck", Record(fy=2027, other_val=None), "maybe_missing"),
        ("addition", Record(fy=2027, year_built=1980, bldg_val=1), "unknown"),
        ("other", Record(fy=2027), "unknown"),
    ],
)
def test_newer_record(kind, record, check):
    got, text = record_check(kind, record)
    assert got == check
    assert text
    assert "FY2027" in text
    low = text.lower()
    # careful words: "may", "cannot tell", never "is on the record" / "is not on the record"
    assert "is on the record" not in low
    assert "is not on the record" not in low
    if check != "unknown":
        assert " may " in f" {low} "


def test_money_in_words():
    _, text = record_check("pool", Record(fy=2027, other_val=12_300))
    assert "$12,300" in text
