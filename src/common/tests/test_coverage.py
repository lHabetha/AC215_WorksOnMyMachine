from earthgrep import coverage


def test_hot_countries_list() -> None:
    hot = coverage.hot_countries()
    assert len(hot) == 27  # the US and 26 European countries
    assert {"US", "DE", "FR", "GB", "UA", "SK"} <= hot
    assert not {"CA", "MX", "BR", "GF", "RO", "GR"} & hot


def test_is_cold() -> None:
    assert coverage.is_cold("CA-ON")
    assert coverage.is_cold("BZ")
    assert coverage.is_cold("br-sp")
    assert not coverage.is_cold("US-CA")  # California, not Canada
    assert not coverage.is_cold("US")
    assert not coverage.is_cold("US-NONE")
    assert not coverage.is_cold("DE-BY")
    assert not coverage.is_cold("ALL")
    assert coverage.cold_regions(["US-MA", "CA-QC", "MX"]) == ["CA-QC", "MX"]
    assert coverage.is_cold("DE-BY", frozenset({"US"}))
