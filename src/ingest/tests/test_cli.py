import pytest

from earthgrep_ingest.__main__ import main


def test_cli_parses_and_is_not_implemented_yet():
    with pytest.raises(NotImplementedError):
        main(["--year", "2024", "--levels", "320", "80", "20"])


def test_cli_help_exits_cleanly():
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
