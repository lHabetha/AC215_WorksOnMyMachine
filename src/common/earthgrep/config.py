"""Settings shared by all components, from EARTHGREP_* environment variables or a .env file (see .env.example).

Secrets (LLM keys, GCP credentials) are NOT read here; each component reads its own from the environment
or GCP Secret Manager, and they never enter the repo.
"""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from earthgrep.levels import SearchTiers

_DEFAULT_TIERS = SearchTiers()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="EARTHGREP_", env_file=".env", extra="ignore", frozen=True, populate_by_name=True
    )

    data_dir: Path = Path("data")  # local root mirroring the bucket layout (docs/CONTEXT.md 5.13)
    bucket: str | None = None  # gs://earthgrep-<env>; None = local only
    # Root URL of build inputs/outputs (local path, gs://, s3://), read through fsspec; None = data_dir.
    store: str | None = None
    years: Annotated[tuple[int, ...], NoDecode] = (2024,)  # EARTHGREP_YEARS=2019,2024

    # Search tiers in metres, coarse to fine; all [open] (docs/decisions.md D3). EARTHGREP_COARSE_M=off skips it.
    coarse_m: int | None = _DEFAULT_TIERS.coarse_m
    ann_m: int = _DEFAULT_TIERS.ann_m
    fine_m: int = _DEFAULT_TIERS.fine_m

    # index service (docs/decisions.md D3): auto = FAISS if built for index_factory, else exact brute force
    index_backend: Literal["auto", "exact", "faiss"] = "auto"
    index_factory: str = "IVF16384_HNSW32,PQ32"  # test 7: PQ32 + 10x re-rank, recall >= 0.97 on prototypes
    index_nprobe: int = Field(128, ge=1)
    index_mmap: bool = True  # memory-map inverted lists; RAM need not hold the whole index (test 7)
    index_rerank: int = Field(10, ge=0)  # re-rank rerank * k ANN candidates exactly; 0 = off

    index_url: str = "http://localhost:9100"
    search_url: str = "http://localhost:9200"
    request_timeout_s: float = Field(120, gt=0)

    # MS2 serving (infra/README.md). The un-prefixed names are what infra/compose/{app,laptop}.yml set.
    layer: str = "l40-2024"  # EARTHGREP_LAYER
    redis_url: str = Field("redis://localhost:6379/0", validation_alias="REDIS_URL")
    database_url: str | None = Field(None, validation_alias="DATABASE_URL")
    search_internal_token: str | None = Field(None, validation_alias="SEARCH_INTERNAL_TOKEN")  # X-Internal-Token
    version: str = "dev"  # EARTHGREP_VERSION: git sha, baked into the images at build time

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
