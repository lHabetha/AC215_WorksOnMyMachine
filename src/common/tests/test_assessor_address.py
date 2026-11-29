"""earthgrep.assessor.address on the traps of the 15 Cape Cod towns' records (docs/assessor/CONTRACT.md)."""

import pytest

from earthgrep.assessor.address import (
    edit_distance,
    norm_unit,
    parse_number,
    parse_query,
    parse_record,
    place_key,
    street,
    title_case,
)

DENNIS = {"DE": "DENNIS", "ED": "EAST DENNIS", "WD": "WEST DENNIS", "SD": "SOUTH DENNIS", "DP": "DENNIS PORT"}


@pytest.mark.parametrize(
    ("args", "display", "keys", "unit", "village"),
    [
        (("52 BRIDLE PATH, MARSTON MILLS", "52", "BRIDLE PATH"), "52 Bridle Path", ["BRIDLE PATH"], None,
         "MARSTON MILLS"),
        (("1090 MAIN ST./RTE 6A(W.BARN.), WEST BARNSTABLE", "1090", "MAIN ST./RTE 6A(W.BARN.)"),
         "1090 Main St / Rte 6A", ["MAIN ST", "RTE 6A"], None, "WEST BARNSTABLE"),
        (("683 MAIN STREET (OST.) #B1, OSTERVILLE", "683", "MAIN STREET (OST.) #B1"), "683 Main Street #B1",
         ["MAIN ST"], "B1", "OSTERVILLE"),
        (("39 SEASIDE AVENUE DE", "39", "SEASIDE AVENUE DE"), "39 Seaside Avenue", ["SEASIDE AVE"], None, "DENNIS"),
        (("61-U-42 OLD WHARF ROAD DP", "61", "OLD WHARF ROAD DP", "U-42"), "61 Old Wharf Road #U-42",
         ["OLD WHARF RD"], "U-42", "DENNIS PORT"),
        (("446-U1 COMMERCIAL ST", "446", "COMMERCIAL ST", "U1"), "446 Commercial St #U1", ["COMMERCIAL ST"], "U1",
         None),
        (("14-3-B HAROLD ST", "14", "HAROLD ST", "3-B"), "14 Harold St #3-B", ["HAROLD ST"], "3-B", None),
        (("40  KARYN JANE AVE", "40", "KARYN JANE AVE"), "40 Karyn Jane Ave", ["KARYN JANE AVE"], None, None),
        (("0 MAIN STREET REAR", "0", "MAIN STREET REAR"), "0 Main Street Rear", ["MAIN ST"], None, None),
        (("5 GREAT NECK RD, NORTH", "5", "GREAT NECK RD, NORTH"), "5 Great Neck Rd North", ["GREAT NECK RD N"], None,
         None),
        (("1029 IYANNOUGH ROAD/RTE132, HYANNIS", "1029", "IYANNOUGH ROAD/RTE132"), "1029 Iyannough Road / Rte 132",
         ["IYANNOUGH RD", "RTE 132"], None, "HYANNIS"),
        (("43 FIRST AVENUE (HYANNIS), HYANNIS", "43", "FIRST AVENUE (HYANNIS)"), "43 First Avenue", ["1ST AVE"],
         None, "HYANNIS"),
        (("4 POMPS LOT RD", "4", "POMPS LOT RD"), "4 Pomps Lot Rd", ["POMPS LOT RD"], None, None),
        (("3 RODOALPH`S WAY DE", "3", "RODOALPH`S WAY DE"), "3 Rodoalph's Way", ["RODOALPHS WAY"], None, "DENNIS"),
        (("PHEASANT COVE CIR", None, "PHEASANT COVE CIR"), "Pheasant Cove Cir", ["PHEASANT COVE CIR"], None, None),
    ],
)  # fmt: skip
def test_parse_record_traps(args, display, keys, unit, village):
    r = parse_record(*args, codes=DENNIS)
    assert r is not None
    assert r.display == display
    assert [s.key for s in r.streets] == keys
    assert r.unit == unit
    assert r.village == village


def test_parse_record_without_street():
    assert parse_record(None, None, None) is None
    assert parse_record("", "5", "") is None


@pytest.mark.parametrize(
    ("text", "number", "numbers", "unit"),
    [
        ("52", 52, (52,), None),
        ("150B", 150, (150,), "B"),
        ("446-U1", 446, (446,), "U1"),
        ("14-3-B", 14, (14,), "3-B"),
        ("1936-1942", 1936, (1936, 1942), None),
        ("14 &16", 14, (14, 16), None),
        ("927 -935", 927, (927, 935), None),
        ("1-77", 1, (1,), "77"),
    ],
)
def test_parse_number(text, number, numbers, unit):
    n = parse_number(text)
    assert n is not None
    assert (n.number, n.numbers, n.unit) == (number, numbers, unit)


def test_parse_number_none():
    assert parse_number("MAIN") is None
    assert parse_number("") is None


def test_street_keys_unify_spellings():
    same = ["SAINT CATHERINE AVENUE", "St Catherine Ave", "st. catherine av"]
    assert {street(s).key for s in same} == {"SAINT CATHERINE AVE"}
    assert street("Main St").key == "MAIN ST"
    assert street("Main Street").core == "MAIN"
    assert street("North Falmouth Highway").key == street("N FALMOUTH HWY").key
    assert street("MA-28").key == street("Route 28").key == street("RTE 28").key == "RTE 28"
    assert street("Pine Lane Extension").key == street("PINE LN EXT").key
    assert street("First Avenue").key == street("1st Ave").key
    assert street("Phinney's Lane").key == street("PHINNEYS LN").key
    assert street("E Street").key == "E ST"  # a street named E keeps its letter


def test_place_keys():
    assert place_key("Marstons Mills") == place_key("MARSTON MILLS")
    assert place_key("West Barnstable") == place_key("W. Barnstable")


def test_title_case():
    assert title_case("MCCARTHY LN") == "McCarthy Ln"
    assert title_case("O'NEIL WAY") == "O'Neil Way"
    assert title_case("PHINNEY'S LANE") == "Phinney's Lane"
    assert title_case("CAP'N JAC'S ROAD") == "Cap'n Jac's Road"
    assert title_case("ROUTE 6A") == "Route 6A"
    assert title_case("1ST AVE") == "1st Ave"
    assert title_case("HEAD OF THE BAY RD") == "Head of the Bay Rd"
    assert title_case("FALMOUTH-SANDWICH ROAD") == "Falmouth-Sandwich Road"
    assert title_case("MACARTHUR BLVD") == "Macarthur Blvd"  # "Mac" is not always a prefix (Mack, Macy)


PLACES = {place_key(p): True for p in ["Hyannis", "Marston Mills", "West Barnstable", "Barnstable", "Dennis Port"]}


@pytest.mark.parametrize(
    ("text", "number", "street_tokens", "places"),
    [
        ("52 bridle path marstons mills ma 02648", 52, ["BRIDLE", "PATH"], ["MARSTON MILL"]),
        ("52 Bridle Path, Marstons Mills, Cape Cod", 52, ["BRIDLE", "PATH"], ["MARSTON MILL"]),
        ("Hyannis, 77 delta st", 77, ["DELTA", "ST"], ["HYANNI"]),
        ("1090 Route 6A West Barnstable", 1090, ["RTE", "6A"], ["W BARNSTABLE"]),
        ("1090 MA-28", 1090, ["RTE", "28"], []),
        ("St Catherine Ave 1", 1, ["SAINT", "CATHERINE", "AVE"], []),
        ("52 Hyanis Rd", 52, ["HYANIS", "RD"], []),  # a place word before a street type stays a street word
        ("Main St, Hyanis", None, ["MAIN", "ST"], ["HYANNI"]),  # one typo in a place name
        ("Dennis Port, Elm St", None, ["ELM", "ST"], ["DENNI PORT"]),
    ],
)
def test_parse_query(text, number, street_tokens, places):
    q = parse_query(text, PLACES)
    assert (q.number.number if q.number else None) == number
    assert q.street_tokens == street_tokens
    assert q.places == places


def test_parse_query_units_brackets_and_two_names():
    q = parse_query("683 Main St (OST.) #B1, Osterville", {})
    assert q.unit == "B1"
    assert q.street_tokens[:2] == ["MAIN", "ST"]
    q = parse_query("1090 MAIN ST./RTE 6A(W.BARN.)", {})
    assert q.street_tokens == ["MAIN", "ST"]
    assert q.extra_readings == [["RTE", "6A"]]
    q = parse_query("18 18A & 18B Lorena Rd", {})
    assert q.number is not None
    assert q.number.number == 18
    assert q.street_tokens == ["LORENA", "RD"]
    q = parse_query("446-U1 Commercial Street", {})
    assert q.unit == "U1"
    q = parse_query("0 Main Street Rear", {})
    assert q.qualifier == "REAR"
    assert q.street_tokens == ["MAIN", "ST"]


def test_parse_query_typeahead_keeps_raw_last_word():
    q = parse_query("320 ste", {})
    assert ["STE"] in q.readings  # "ste" may be the start of STEVENS, not a street type


def test_norm_unit_and_edit_distance():
    assert norm_unit("U-1") == norm_unit("Unit 1") == norm_unit("#1") == "1"
    assert norm_unit(None) is None
    assert edit_distance("BRIDLE", "BRIDLE") == 0
    assert edit_distance("BRDLE", "BRIDLE") == 1
    assert edit_distance("BIRDLE", "BRIDLE") == 1  # a swap counts once
    assert edit_distance("ABCDEFG", "XYZ", 2) == 3  # capped at limit + 1
