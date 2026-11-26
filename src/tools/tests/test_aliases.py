import json
import time

import pytest

from earthgrep_tools import aliases, aliases_build
from earthgrep_tools.__main__ import main
from earthgrep_tools.aliases import (
    ALL,
    GROUPS,
    area_km2,
    cell_estimate,
    compact,
    conus_ids,
    expand,
    region_ids,
    resolve,
)
from earthgrep_tools.states import COUNTRY_NAMES, regions


def test_every_index_region_is_in_the_table_with_a_wikidata_id():
    assert set(region_ids()) == {r.id for r in regions()}
    assert len(region_ids()) == 581
    assert len(conus_ids()) == 49
    assert all(aliases._data()[0][r].wikidata for r in region_ids())
    assert all(resolve(r).regions == [r] for r in region_ids() if r != "PA")  # every id resolves to itself ...
    assert resolve("PA").regions == ["US-PA"]  # ... but bare two letters are US states


@pytest.mark.parametrize(
    ("term", "want"),
    [
        ("Massachusetts", ["US-MA"]),
        ("MA", ["US-MA"]),
        (" us-ma ", ["US-MA"]),
        ("Bavaria", ["DE-BY"]),  # English Wikidata label
        ("Bayern", ["DE-BY"]),  # the index's own name
        ("North Rhine-Westphalia", ["DE-NW"]),
        ("Île-de-France", ["FR-IDF"]),
        ("ile de france", ["FR-IDF"]),
        ("Catalonia", ["ES-CatalunaCatalunya"]),
        ("Biobío Region", ["CL-Regia3NDelBaoBao"]),  # mojibake in the index name, fixed
        ("Germany", ["DE"]),
        ("the Netherlands", ["NL"]),
        ("USA", ["US"]),
        ("UK", ["GB"]),
        ("DE", ["US-DE"]),  # bare two letters are US states, as in states.py
        ("CAN", ["CA"]),  # ISO3
        ("Mexico", ["MX"]),  # the country beats the State of Mexico
        ("Florida", ["US-FL"]),  # not Uruguay's Florida department
        ("New England", ["US-CT", "US-MA", "US-ME", "US-NH", "US-RI", "US-VT"]),
        ("Scandinavia", ["DK", "NO", "SE"]),
        ("everywhere", [ALL]),
    ],
)
def test_resolves_to_regions(term, want):
    m = resolve(term)
    assert m.status == "regions"
    assert m.regions == want


def test_contiguous_us_is_the_49_regions():
    m = resolve("lower 48")
    assert m.label == "Contiguous US"
    assert m.regions == conus_ids()
    assert "US-AK" not in m.regions


@pytest.mark.parametrize(("term", "n"), [("Georgia", 2), ("Córdoba", 2), ("Santa Cruz", 2), ("Amazonas", 4)])
def test_ambiguous_names_list_options(term, n):
    m = resolve(term)
    assert m.status == "ambiguous"
    assert len(m.options) == n
    assert m.regions == []


def test_georgia_names_the_country_as_outside():
    opts = {o.label: o for o in resolve("Georgia").options}
    assert opts["Georgia (United States)"].regions == ["US-GA"]
    assert opts["Georgia, the country (outside our coverage)"].outside


def test_city_or_state_asks():
    labels = [o.label for o in resolve("New York").options]
    assert "New York City (a polygon)" in labels
    assert "New York (United States)" in labels


@pytest.mark.parametrize("term", ["Kenya", "Puerto Rico", "Africa", "Japan"])
def test_outside_coverage(term):
    m = resolve(term)
    assert m.status == "outside"
    assert m.missing


@pytest.mark.parametrize("term", ["Middlesex County", "national parks", "within 5 km of the coast", "Boston"])
def test_anything_else_needs_a_polygon(term):
    assert resolve(term).status == "unknown"


def test_partial_groups_name_what_is_missing():
    m = resolve("Europe")
    assert "Croatia" in m.missing
    assert set(m.regions) <= set(COUNTRY_NAMES)
    assert resolve("Iberian Peninsula").missing == ["Andorra"]
    assert resolve("Benelux").missing == []  # Luxembourg is in the index since the 2025 recluster


def test_groups_only_name_known_regions():
    for g in GROUPS:
        assert expand(g.members), g.name


def test_compact_and_expand_round_trip():
    assert compact(["US-MA", "US-RI"]) == ["US-MA", "US-RI"]
    assert compact(region_ids("DE")) == ["DE"]
    assert compact(region_ids()) == [ALL]
    assert expand(["NL", "UY"]) == ["NL", *region_ids("UY")]
    with pytest.raises(KeyError):
        expand(["Atlantis"])


def test_cell_estimates_match_the_measured_build():
    # 2025 l320 build (experiments/aws-320m/results/20261026T060233Z/verify-2025-l320.json)
    measured = {"US-RI": 27_872, "NL": 405_622, "UY-MO": 5_155, "UY-TA": 155_985}
    for rid, cells in measured.items():
        assert cell_estimate([rid], 320) == pytest.approx(cells, rel=0.02)
    assert cell_estimate(["US-MA"], 40) == pytest.approx(13e6, rel=0.05)  # final proposal: 13 M
    assert cell_estimate(["conus"], 40) == pytest.approx(4.9e9, rel=0.02)
    assert cell_estimate([ALL], 40) == pytest.approx(27e9, rel=0.03)
    assert cell_estimate(["US-MA"], 40) == pytest.approx(area_km2(["US-MA"]) * 1e6 / 1600, rel=1e-3)


def test_resolve_is_fast():
    resolve("warm up")
    t = time.perf_counter()
    for term in ["New England", "Bavaria", "Georgia", "Kenya", "lower 48"]:
        resolve(term)
    assert time.perf_counter() - t < 0.05


def test_build_from_a_recorded_wikidata_answer(tmp_path):
    raw = {
        "countries": [
            {"c": "http://www.wikidata.org/entity/Q55", "iso": "NL", "iso3": "NLD", "name": "Holland", "kind": "alt"},
            {"c": "http://www.wikidata.org/entity/Q114", "iso": "KE", "iso3": "KEN", "name": "Kenya", "kind": "label"},
        ],
        "subdivisions": [
            {"r": "http://www.wikidata.org/entity/Q771", "code": "US-MA", "name": "Bay State", "kind": "alt"},
            {"r": "http://www.wikidata.org/entity/Q771", "code": "US-MA", "name": "Massachusetts", "kind": "label-en"},
            {"r": "http://www.wikidata.org/entity/Q2170", "name": "Biobío Region", "kind": "label-en"},
        ],
    }
    out = aliases_build.build(raw, tmp_path / "a.json", only={"US-MA", "NL", "CL-Regia3NDelBaoBao"})
    d = json.loads(out.read_text())
    rs = {r["id"]: r for r in d["regions"]}
    assert rs["US-MA"]["wikidata"] == "Q771"
    assert "Bay State" in rs["US-MA"]["names"]
    assert rs["CL-Regia3NDelBaoBao"]["label"] == "Biobío Region"  # from MATCH
    assert rs["CL-Regia3NDelBaoBao"]["name"] == "Región del Bío-Bío"  # mojibake fixed
    assert rs["NL"]["wikidata"] == "Q55"
    assert d["countries"]["KE"]["label"] == "Kenya"
    assert rs["US-MA"]["cells"]["40"] == pytest.approx(13.36e6, rel=0.01)


def test_cli_region(capsys):
    assert main(["region", "New England", "--resolution", "320"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "regions"
    assert out["cells"] == cell_estimate(out["regions"], 320)


def test_cli_build_aliases_reads_a_saved_answer(tmp_path, monkeypatch, capsys):
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"countries": [], "subdivisions": []}))
    seen = {}
    monkeypatch.setattr(aliases_build, "build", lambda r: seen.setdefault("raw", r) and tmp_path / "x.json")
    assert main(["build-aliases", "--raw", str(raw)]) == 0
    assert seen["raw"] == {"countries": [], "subdivisions": []}
