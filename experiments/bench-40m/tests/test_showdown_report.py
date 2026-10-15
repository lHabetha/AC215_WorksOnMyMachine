from bench40m import showdown_report


def test_configs_sort_by_their_numbers_not_as_text():
    lists = {
        "M4": {"q|n256-y10|100": 0, "q|n16-y100|100": 0, "q|n64-y10|100": 0, "q|n16-y10|100": 0},
        "M3": {"q|x1.5|100": 0, "q|x0.4|100": 0},
    }
    assert showdown_report.configs(lists) == [
        ("M3", "x0.4"),
        ("M3", "x1.5"),
        ("M4", "n16-y10"),
        ("M4", "n16-y100"),
        ("M4", "n64-y10"),
        ("M4", "n256-y10"),
    ]
