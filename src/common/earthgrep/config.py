"""Settings shared by all components, read from EARTHGREP_* environment variables (see .env.example).

Secrets (LLM keys, GCP credentials) are NOT read here; each component reads its own from the environment
or GCP Secret Manager, and they never enter the repo.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from earthgrep.levels import SearchTiers


def _int_or_none(v: str | None, default: int | None) -> int | None:
    if v is None:
        return default
    return None if v.strip().lower() in ("", "none", "off") else int(v)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("data")  # local root mirroring the bucket layout (docs/CONTEXT.md 5.13)
    bucket: str | None = None  # gs://earthgrep-<env>; None = local only
    years: tuple[int, ...] = (2024,)
    tiers: SearchTiers = field(default_factory=SearchTiers)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = os.environ if env is None else env
        d = SearchTiers()
        return cls(
            data_dir=Path(e.get("EARTHGREP_DATA_DIR", "data")),
            bucket=e.get("EARTHGREP_BUCKET") or None,
            years=tuple(int(y) for y in e.get("EARTHGREP_YEARS", "2024").split(",")),
            tiers=SearchTiers(
                ann_m=int(e.get("EARTHGREP_ANN_M", d.ann_m)),
                fine_m=int(e.get("EARTHGREP_FINE_M", d.fine_m)),
                coarse_m=_int_or_none(e.get("EARTHGREP_COARSE_M"), d.coarse_m),
            ),
        )

    def layer_dir(self, year: int, level_m: int) -> Path:
        return self.data_dir / "layers" / str(year) / f"l{level_m}"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"
