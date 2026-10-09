import pytest

from earthgrep_eval.__main__ import main


def test_cli_parses_and_is_not_implemented_yet():
    with pytest.raises(NotImplementedError):
        main(["--concept", "solar_farm", "--state", "TX"])


def test_cli_help_exits_cleanly():
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
