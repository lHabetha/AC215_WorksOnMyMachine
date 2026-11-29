"""How a finding compares with the assessor's record (docs/assessor/CONTRACT.md, `record_check`).

The public MassGIS record has no list of pools, decks or sheds. It has totals: BLDG_VAL, OTHER_VAL (extra features:
pools, sheds, decks... together), BLD_AREA, YEAR_BUILT, and a fiscal year FY. A Massachusetts FY record values the
property as of 1 January of the year before (FY2026 = 1 January 2025; M.G.L. c. 59 s. 2A). So:

- The record is older than the 2023 photo (FY <= 2023): it cannot show a change between the photos -> `unknown`.
- The record date falls between the photos (FY2024..FY2026 for 2023/2025 flights): the change may have come after
  the record date -> `unknown`, unless the record's building year is already after the first photo
  (-> `maybe_recorded`).
- The record is newer than the 2025 photo (FY >= 2027): totals can hint. A building year after the first photo hints
  that a new building is on it (`maybe_recorded`); no building value with a new building, or no extra-feature value
  with a new pool, shed, deck, dock or solar panels, hints it may not be (`maybe_missing`). Anything else: `unknown`.

The words never say that an item IS or IS NOT on the record, and always name the record's fiscal year."""

from dataclasses import dataclass

from earthgrep.assessor.schema import AFTER_YEAR, BEFORE_YEAR

BUILDING_KINDS = frozenset({"new_building", "site_work"})
EXTRA_KINDS = frozenset({"pool", "outbuilding", "deck", "dock", "solar", "paving"})  # valued in OTHER_VAL, if at all


@dataclass(frozen=True)
class Record:
    """The summed assessor record of one parcel (condominium records added up)."""

    fy: int | None
    records: int = 1
    year_built: int | None = None
    bld_area: int | None = None
    bldg_val: int | None = None
    other_val: int | None = None


def _year(y: int | None) -> int | None:
    """A usable building year: MassGIS writes 0 or 9999 for unknown."""
    return y if y and 1600 <= y <= 2100 else None


def _money(v: int) -> str:
    return f"${v:,}"


def record_check(
    kind: str, record: Record | None, before_year: int = BEFORE_YEAR, after_year: int = AFTER_YEAR
) -> tuple[str, str | None]:
    """(record_check, record_text) of one finding of `kind` on a parcel with `record` (None = no record)."""
    if record is None or record.records == 0 or record.fy is None:
        return "unknown", "There is no assessor record for this parcel in the public data."
    fy = record.fy
    record_date_year = fy - 1  # values as of 1 January of this year
    built = _year(record.year_built)
    head = f"The FY{fy} record (values as of 1 January {record_date_year})"

    if record_date_year <= before_year:
        return "unknown", f"{head} is older than the {before_year} photo, so it cannot show this change."

    newer_than_after = record_date_year > after_year
    if kind in BUILDING_KINDS | {"addition"} and built is not None and built >= before_year:
        return "maybe_recorded", f"{head} gives {built} as the year built. The new work may be on the record."
    if not newer_than_after:
        return "unknown", (
            f"{head} may be from before this change: the {after_year} photo was taken after that date. "
            "Check the town's own record."
        )
    if kind in BUILDING_KINDS:
        if not record.bldg_val:
            return "maybe_missing", f"{head} shows no building value. The new building may not be on the record yet."
        if built is not None:
            return "maybe_missing", (
                f"{head} still gives {built} as the year built. The new building may not be on the record yet."
            )
        return "unknown", f"{head} has a building value of {_money(record.bldg_val)} and no year built."
    if kind == "demolition":
        if not record.bldg_val:
            return "maybe_recorded", f"{head} shows no building value. The removal may be on the record."
        return "unknown", (
            f"{head} has a building value of {_money(record.bldg_val)}. The public record does not list single "
            "buildings, so it cannot tell whether the removed one is still counted."
        )
    if kind in EXTRA_KINDS:
        if not record.other_val:
            return "maybe_missing", (
                f"{head} shows no value for extra features (pools, sheds, decks and similar). "
                "This item may not be on the record."
            )
        return "unknown", (
            f"{head} has {_money(record.other_val)} of extra-feature value. The public record does not list the "
            "items, so it cannot tell whether this one is counted."
        )
    return "unknown", f"{head} has only totals, so it cannot tell whether this change is counted."
