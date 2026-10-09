"""Settings shared by all components, from EARTHGREP_* environment variables or a .env file (see .env.example).

Secrets (LLM keys, GCP credentials) are NOT read here; each component reads its own from the environment
or GCP Secret Manager, and they never enter the repo.
"""

from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from earthgrep.levels import SearchTiers

_DEFAULT_TIERS = SearchTiers()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EARTHGREP_", env_file=".env", extra="ignore", frozen=True)

    data_dir: Path = Path("data")  # local root mirroring the bucket layout (docs/CONTEXT.md 5.13)
    bucket: str | None = None  # gs://earthgrep-<env>; None = local only
    years: Annotated[tuple[int, ...], NoDecode] = (2024,)  # EARTHGREP_YEARS=2019,2024

    # Search tiers in metres, coarse to fine; all [open] (docs/decisions.md D3). EARTHGREP_COARSE_M=off skips it.
    coarse_m: int | None = _DEFAULT_TIERS.coarse_m
    ann_m: int = _DEFAULT_TIERS.ann_m
    fine_m: int = _DEFAULT_TIERS.fine_m

    index_url: str = "http://localhost:9100"
    search_url: str = "http://localhost:9200"
    request_timeout_s: float = Field(120, gt=0)

    @field_validator("years", mode="before")
    @classmethod
    def _split_years(cls, v: object) -> object:
        return tuple(int(y) for y in v.split(",")) if isinstance(v, str) else v

    @field_validator("coarse_m", mode="before")
    @classmethod
    def _coarse_off(cls, v: object) -> object:
        return None if isinstance(v, str) and v.strip().lower() in ("", "none", "off") else v

    @model_validator(mode="after")
    def _check_tiers(self) -> Settings:
        self.tiers  # noqa: B018 (raises ValueError if the levels are not coarse to fine)
        return self

    @property
    def tiers(self) -> SearchTiers:
        return SearchTiers(ann_m=self.ann_m, fine_m=self.fine_m, coarse_m=self.coarse_m)

    def layer_dir(self, year: int, level_m: int) -> Path:
        return self.data_dir / "layers" / str(year) / f"l{level_m}"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"
