from pathlib import Path

import pytest

from earthgrep.config import Settings
from earthgrep.testing import make_layer


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("EARTHGREP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("EARTHGREP_ANN_M", "80")
    monkeypatch.setenv("EARTHGREP_INDEX_FACTORY", "IVF{nlist},PQ16")  # small enough for the synthetic layer
    return Settings(_env_file=None)


@pytest.fixture
def layer_dir(settings: Settings):
    d = settings.layer_dir(2024, 80)
    make_layer(d, level_m=80, size=48)
    return d
