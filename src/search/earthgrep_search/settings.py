"""Settings of the search service (EARTHGREP_* environment, like earthgrep.config.Settings, plus the shared token).

On eg-core (infra/compose/core.yml): EARTHGREP_INDEX_DIR=/mnt/index, EARTHGREP_LAYER=l40-2024, and the build is
/mnt/index/l40-2024/current/ (a symlink the startup script points at the newest copied build). On a laptop the RI
sample from `make sample` lives at data/sample/index/l40-2024/<build_id>/ and is found without a `current` link.
"""

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from earthgrep.agent_schemas import SCAN_N_CELLS
from earthgrep.coverage import hot_countries


class SearchSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EARTHGREP_", env_file=".env", extra="ignore", frozen=True)

    data_dir: Path = Path("data")
    index_dir: Path | None = None  # None = data_dir / "index"
    layer: str = "l40-2024"
    index_build: str | None = None  # pin a build id of `layer`; None = `current`, else the newest build directory
    # Other layers a request may name (l40-2017 ... l320-2025): every layer directory under index_root is loaded, and
    # layers that exist only under <store>/index/ are read from there on demand (earthgrep_search.remote).
    store: str | None = None  # s3://bucket or a local path; gs:// and None = no remote layers
    mirror_dir: Path | None = None  # sparse local copies of remote layers; None = index_root / ".remote"
    fetch_threads: int = Field(64, ge=1)  # ranged GETs in flight per query
    max_fetch_gb: float = Field(20.0, gt=0)  # S3 bytes one query may download (else 422: fewer regions or scan less)
    # The mirrors' disk cache (earthgrep_search.remote.MirrorCache): least recently used pages are evicted beyond the
    # cap, or when the mirror's file system would drop below the floor. On the search box the NVMe holds the local
    # layers and the 4.39 TB change store too, so only a few hundred GB are left (docs/multiyear-change-store.md).
    mirror_max_gb: float = Field(200.0, gt=0)  # bytes all remote-layer mirrors may hold on disk
    # free space a fetch never takes the mirror's file system below (50 on the box: infra/compose/aws-search.yml)
    mirror_min_free_gb: float = Field(10.0, ge=0)
    # Hot/cold tiers (docs/hot-cold-tiers.md): regions of a local layer whose files are not on disk are read from S3
    # through the mirror above. Regions of countries not in hot_countries (earthgrep/data/hot_countries.txt) are the
    # cold ones; with EARTHGREP_COLD_FROM_S3=1 their 40 m regions come from S3 even while their files are on the NVMe.
    hot_countries: list[str] = Field(default_factory=lambda: sorted(hot_countries()))
    cold_from_s3: bool = False
    # Where index builds live in the store (infra/aws/search/sources.env): S3 prefixes, space separated; each layer
    # comes from the first prefix that has a finished build of it (the 2025 recluster first, then the live index/).
    index_prefixes: str = "index"
    # The change store's S3 key (<...>/store) for its cold regions; None = the one history-sync copied (its SOURCE
    # file), else the newest under history/build/ with the same build id.
    history_store_key: str | None = None

    # /v1/search
    workers: int = Field(0, ge=0)  # scan processes; 0 = one per CPU
    top_cells: int = Field(20_000, ge=100)  # best cells kept per query before merging them into sites
    chunk_cells: int = Field(1 << 18, ge=1024)  # cells decoded and scored per matrix product in a worker

    # v2 (search agent v2, earthgrep_search.scanv2): the scan rule's n and how many cells a v2 scan keeps (E1 sets both)
    scan_n_cells: int = Field(SCAN_N_CELLS, ge=1)  # n of max(0.6 % of the scope, n): what a 0.5 s query scans
    v2_top_cells: int = Field(100_000, ge=100)  # cap on best cells kept (200 per place asked for, >= top_cells)
    cell_cache: int = Field(1_000_000, ge=1)  # cell vectors remembered for LR (earthgrep_search.cellcache)
    scopes: bool = False  # EARTHGREP_SCOPES=1: polygon masks (/v1/scopes, scope_id; earthgrep_search.scopes)
    scopes_dir: Path | None = None  # None = index_root / ".scopes"
    scope_max_cells: int = Field(1_000_000_000, ge=1)  # cells inside one polygon (4 bytes each on disk)
    scope_max_read_cells: int = Field(5_000_000_000, ge=1)  # cells of the touched regions read to make a mask

    # /v1/change (multiyear change queries, docs/multiyear-new-england.md step 3; nothing calls it yet)
    change: bool = False  # EARTHGREP_CHANGE=1 turns /v1/change on (needs both layers on local disk)
    # anchor-year cells above the line kept per query: New England solar 2018 -> 2023 had 4.5 M in the scanned 10 %
    change_max_cells: int = Field(6_000_000, ge=1000)
    change_top_cells: int = Field(50_000, ge=100)  # cells with the largest change merged into sites
    # the change store (earthgrep_search.history.store): directories holding its files, searched in order (the NVMe,
    # then an extra disk); empty = none. With a store, /v1/change answers from it for any two of its years.
    history_dirs: list[Path] = []
    history_max_rows: int = Field(50_000_000, ge=1000)  # store rows one change query may read (128 B each)
    history_threads: int = Field(8, ge=1)

    # /v1/vectors
    vectors_source: str = "gcs"  # tile index whose files are read: "gcs" (Google's bucket) or "sourcecoop"
    cache_dir: Path | None = None  # None = data_dir / "cache"; tile index + block cache (aef-blocks/)
    block_cache_ram: int = Field(24, ge=0)  # raw int8 blocks (1024 x 1024 x 64 = 64 MiB each) kept in RAM
    block_cache_disk_gb: float = Field(20.0, ge=0)  # block cache on local disk; 0 = off
    # The readers of every other layer (older years, other levels: /v1/vectors with `layer`, cell vectors for LR and
    # change lines) share ONE budget instead of each taking the two above: on the search box the cache is on the
    # 100 GB root disk, where nine older years at 40 GB each would fill it (earthgrep_search.vectors.SharedBlocks).
    block_cache_other_ram: int = Field(8, ge=0)  # blocks (64 MiB each) in RAM over all other layers' readers
    block_cache_other_disk_gb: float = Field(10.0, ge=0)  # disk over all other layers' readers; 0 = off
    read_threads: int = Field(16, ge=1)  # COG blocks read in parallel
    band_threads: int = Field(64, ge=1)  # band requests in flight over all those blocks (64 bands per block)
    # MassGIS aerial photos copied to the NVMe (infra/aws/massgis/to-nvme.sh); None = POST /v1/massgis/chip off
    massgis_dir: Path | None = None
    prefetch_tile_index: bool = False  # load the AEF tile index (75 MB download once) at start-up, not on first use

    # X-Internal-Token: SEARCH_INTERNAL_TOKEN (the name every VM's .env uses), required unless explicitly disabled
    internal_token: str = Field("", validation_alias=AliasChoices("SEARCH_INTERNAL_TOKEN", "EARTHGREP_INTERNAL_TOKEN"))
    allow_no_token: bool = False  # EARTHGREP_ALLOW_NO_TOKEN=1: laptop/CI stacks without a token accept any request

    @property
    def index_root(self) -> Path:
        return self.index_dir if self.index_dir is not None else self.data_dir / "index"

    @property
    def scopes_root(self) -> Path:
        return self.scopes_dir if self.scopes_dir is not None else self.index_root / ".scopes"

    @property
    def mirror_root(self) -> Path:
        return self.mirror_dir if self.mirror_dir is not None else self.index_root / ".remote"

    @property
    def cache_root(self) -> Path:
        return self.cache_dir if self.cache_dir is not None else self.data_dir / "cache"
