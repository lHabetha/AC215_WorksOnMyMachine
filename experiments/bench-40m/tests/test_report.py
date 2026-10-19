from bench40m.report import group_recall, memory_gb, quality_table


def _recall():
    # recall[variant][query][K][y]
    return {
        "v1": {"a": {"100": {"10": 1.0}}, "b": {"100": {"10": 0.5}}, "c": {"100": {"10": 0.0}}},
        "v2": {"a": {"100": {"10": 0.8}}, "b": {"100": {"10": 0.6}}, "c": {"100": {"10": 0.4}}},
    }


QUERIES = [
    {"query_id": "a", "rarity": "rare", "sets": ["all", "confirmed"]},
    {"query_id": "b", "rarity": "rare", "sets": ["all"]},
    {"query_id": "c", "rarity": "common", "sets": ["confirmed"]},
]


def test_group_recall_averages_by_set_and_rarity():
    g = group_recall(_recall(), QUERIES, "100", "10")
    assert g["v1"] == {"confirmed_rare": 1.0, "confirmed_common": 0.0, "all_rare": 0.75, "all_common": None}
    assert g["v2"]["all_rare"] == 0.7


def test_memory_gb_counts_packed_bits():
    assert memory_gb({"k": 32, "bits": 4}, 5_373_953_730) == 85.98
    assert memory_gb({"k": 64, "bits": 1}, 5_373_953_730) == 42.99
    assert memory_gb({"k": 16, "bits": None}, 1_000_000_000) == 64.0  # float32


def test_quality_table_markdown_rows():
    md = quality_table(
        _recall(),
        QUERIES,
        [{"name": "v1", "k": 16, "bits": 4}, {"name": "v2", "k": 16, "bits": 8}],
        n_valid=10**9,
        cells=[("100", "10")],
    )
    lines = md.splitlines()
    assert lines[0].startswith("| variant | GB |")
    assert lines[2] == "| v1 | 8.0 | 1.00 | 0.00 | 0.75 | n/a |"
