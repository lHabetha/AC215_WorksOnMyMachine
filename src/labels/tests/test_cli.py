import pytest

from earthgrep_labels.__main__ import main


def test_cli_parses_and_is_not_implemented_yet():
    with pytest.raises(NotImplementedError):
        main(["seeds", "--concept", "solar_farm"])


def test_cli_help_exits_cleanly():
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
