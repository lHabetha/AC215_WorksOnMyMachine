import pytest
from pydantic import ValidationError

from earthgrep.config import Settings


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for k, v in env.items():
        monkeypatch.setenv(f"EARTHGREP_{k}", v)
    return Settings(_env_file=None)  # ignore a developer's .env


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings(monkeypatch)
    assert s.tiers.levels == [320, 80, 20]
    assert s.years == (2024,)


def test_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings(monkeypatch, ANN_M="40", FINE_M="10", COARSE_M="off", YEARS="2019,2024", DATA_DIR="/data")
    assert s.tiers.levels == [40, 10]
    assert s.years == (2019, 2024)
    assert s.layer_dir(2024, 40).as_posix() == "/data/layers/2024/l40"


def test_rejects_tiers_out_of_order(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="coarse to fine"):
        _settings(monkeypatch, ANN_M="20", FINE_M="80")


def test_rejects_non_overview_level(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="power of two"):
        _settings(monkeypatch, ANN_M="100")
