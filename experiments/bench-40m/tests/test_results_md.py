from bench40m import results_md

QUERIES = [
    {"query_id": "a", "rarity": "rare", "sets": ["confirmed", "all"]},
    {"query_id": "b", "rarity": "common", "sets": ["confirmed", "all"]},
    {"query_id": "c", "rarity": "rare", "sets": ["all"]},
]


def _sweep_row(qid, first, rerank, recall):
    return {
        "query_id": qid,
        "first_pass_s": {"c1": 0.01, "c10000": first, "c500000": 9.0},
        "per_c": {
            "1000": {"map_s": 0.001, "cold": {"total_s": rerank}, "warm": {"total_s": 0.0}, "recall": {"100": recall}}
        },
    }


def test_sweep_point_uses_the_10k_first_pass_and_cold_rerank_and_the_group():
    sw = {"queries": [_sweep_row("a", 0.2, 0.05, 0.9), _sweep_row("b", 0.4, 0.05, 0.5), _sweep_row("c", 9, 9, 0.0)]}
    rare = results_md.sweep_point(sw, QUERIES, "confirmed_rare", 100, 1000)
    assert rare["rec"] == [0.9]
    assert abs(rare["lat"][0] - 0.251) < 1e-9


def test_phase_e_table_has_the_baseline_and_each_variant():
    sw = {
        "run_id": "S",
        "exact_run": "E",
        "first_pass_threads": 64,
        "variant": {"name": "pca32-b4"},
        "code_bytes": 86e9,
        "build_s": 100,
        "queries": [_sweep_row("a", 0.2, 0.05, 0.9), _sweep_row("b", 0.4, 0.05, 0.5)],
    }
    base = {
        "run_id": "B",
        "exact_run": "E",
        "threads": 32,
        "bytes_in_ram": 344e9,
        "load_s": 120,
        "queries": [
            {"query_id": q, "per_k": {"100": {"s": 3.0, "recall": 1.0}, "1000": {"s": 3.1, "recall": 1.0}}}
            for q in ("a", "b")
        ],
    }
    md = results_md.phase_e_section([sw], base, QUERIES)
    lines = md.splitlines()
    base_row = next(line for line in lines if line.startswith("| int8 64-d"))
    assert "| 344 | 120 | 3000 |" in base_row
    var_row = next(line for line in lines if "pca32-b4" in line)
    assert "| 86.0 | 100 | 351 |" in var_row  # median of 251 ms and 451 ms
    assert "| 0.900 | 0.500 |" in var_row


def test_phase_f_rows_per_nprobe():
    f = {
        "run_id": "F",
        "scan_threads": 64,
        "k": 16384,
        "m": 1,
        "variant": {"name": "pca32-b4"},
        "code_bytes": 86e9,
        "sweep": [
            {
                "nprobe": 4,
                "scanned_share": 0.0123,
                "queries": [
                    {
                        "query_id": "a",
                        "centroid_s": 0.001,
                        "scan_s": 0.01,
                        "lookup_s": 0.002,
                        "map_s": {"1000": 0.001},
                        "rerank_s": {"1000": {"cold": 0.02, "warm": 0.01}},
                        "recall": {"100": {"1000": 0.8}},
                    },
                ],
            }
        ],
    }
    md = results_md.phase_f_section([f], QUERIES, 100, 1000)
    row = next(line for line in md.splitlines() if "k=16384" in line)
    assert "| 4 | 1.23 | 34 | 0.800 | n/a | 86.0 |" in row


def test_phase_e_refuses_results_of_different_exact_runs():
    import pytest

    sw = {"exact_run": "E1", "queries": []}
    with pytest.raises(ValueError, match="different exact runs"):
        results_md.phase_e_section([sw], {"exact_run": "E2", "queries": []}, QUERIES)


def test_phase_f_uses_the_first_pass_timed_at_c_and_flags_rows_timed_at_c_max():
    row = {
        "query_id": "a",
        "centroid_s": 0.001,
        "scan_s": 0.03,
        "lookup_s": 0.006,
        "map_s": {"1000": 0.001},
        "rerank_s": {"1000": {"cold": 0.02, "warm": 0.01}},
        "recall": {"100": {"1000": 0.8}},
    }
    f = {
        "run_id": "F",
        "scan_threads": 64,
        "k": 16384,
        "m": 1,
        "variant": {"name": "pca32-b4"},
        "code_bytes": 86e9,
        "sweep": [{"nprobe": 4, "scanned_share": 0.01, "queries": [row | {"first_pass_s": {"1000": 0.004}}]}],
    }
    md = results_md.phase_f_section([f], QUERIES, 100, 1000)
    assert "| 25 |" in md  # 4 + 1 + 20 ms
    assert "‡" not in md
    old = f | {"sweep": [{"nprobe": 4, "scanned_share": 0.01, "queries": [row]}]}
    md = results_md.phase_f_section([old], QUERIES, 100, 1000)
    assert "| 58 |" in md  # 37 + 1 + 20 ms, first pass of C_max
    assert "‡" in md


def test_showdown_section_copies_the_summary_of_the_report_and_links_the_rest():
    report = "# Showdown T\n\nRuns a, b.\n\nMedians.\n\n| method |\n|---|\n| M0 |\n\n## q1\n\n| per query |\n"
    out = results_md.showdown_section(report, "showdown-T")
    assert out.startswith("## Showdown")
    assert "Runs a, b." in out
    assert "| M0 |" in out
    assert "per query" not in out
    assert "showdown-T/showdown-report.md" in out
    assert "showdown-T/showdown-report.html" in out
