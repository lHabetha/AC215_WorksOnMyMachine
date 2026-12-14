"""Settings of the tools library, from EARTHGREP_TOOLS_* environment variables (REDIS_URL is shared with the stack).

Endpoints and limits measured on 20 Oct 2026 are in docs/ms2/tools.md.
"""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

USER_AGENT = "earthgrep/0.1 (linus@earthgrep.com)"  # docs/ms2/agent-contracts.md: on every outside request


class ToolSettings(BaseSettings):
    # validate_by_name: tests and callers can pass osm_backend=... although the environment names are aliases
    model_config = SettingsConfigDict(
        env_prefix="EARTHGREP_TOOLS_", env_file=".env", extra="ignore", frozen=True, validate_by_name=True
    )

    user_agent: str = USER_AGENT
    # None = in-memory cache only (laptop, tests). On the VMs REDIS_URL is set by infra/compose.
    redis_url: str | None = Field(None, validation_alias=AliasChoices("EARTHGREP_TOOLS_REDIS_URL", "REDIS_URL"))
    cache_ttl_s: int = Field(24 * 3600, ge=0)
    cache_prefix: str = "tools:"
    # Laptops whose IPv6 route is black-holed (this team's network): bind to 0.0.0.0 so every request uses IPv4.
    ipv4_only: bool = False
    max_attempts: int = Field(4, ge=1)
    backoff_s: float = Field(2.0, ge=0)  # first retry wait; doubles per attempt, Retry-After wins when larger

    # Overpass: first URL is the primary, the others are mirrors (tried on 429/5xx/timeouts, and raced after
    # overpass_hedge_s without an answer). overpass-api.de answers 406 without a User-Agent.
    overpass_urls: tuple[str, ...] = (
        "https://overpass-api.de/api/interpreter",
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    )
    overpass_timeout_s: float = Field(120, gt=0)
    overpass_hedge_s: float = Field(10, gt=0)
    overpass_min_interval_s: float = Field(1.0, ge=0)
    overpass_max_chunks: int = Field(3, ge=1)  # 5-degree boxes per CONUS-wide query (see osm.py)
    # Wall clock for a chunked (CONUS-wide) search: boxes not answered by then are dropped (complete=False).
    # 6 boxes took 297 s on 20 Oct 2026, more than a whole agent job (AGENT_TIMEOUT_S=300).
    overpass_budget_s: float = Field(90, gt=0)

    # osm_find backend (osm.py): "overpass" (public servers) or "postgis" (the Geo VM, docs/ms2/geo.md). Unprefixed
    # names, as written into /opt/earthgrep/.env by infra/gcp/connect-geo.sh. The DSN holds the osm_reader password.
    osm_backend: Literal["overpass", "postgis"] = Field(
        "overpass", validation_alias=AliasChoices("EARTHGREP_OSM_BACKEND", "EARTHGREP_TOOLS_OSM_BACKEND")
    )
    osm_dsn: SecretStr | None = Field(
        None, validation_alias=AliasChoices("EARTHGREP_OSM_DSN", "EARTHGREP_TOOLS_OSM_DSN")
    )
    osm_pg_connect_timeout_s: int = Field(5, ge=1)
    osm_pg_timeout_s: float = Field(20, gt=0)  # per query; the role osm_reader also has a 60 s statement_timeout
    # Time allowed for counting all matches (step 1 of osm_pg.py) before it is repeated without counting; 0 = off
    # (count within osm_pg_timeout_s). Counting sorts every match, so a common tag over a large area (landuse=
    # residential in New England) spends the whole 20 s before the fast uncounted query runs. Off by default.
    osm_pg_count_timeout_s: float = Field(0, ge=0)
    # Matches fetched (centres only) before sampling; beyond this the sample comes from the first ones found.
    osm_pg_max_candidates: int = Field(20000, ge=1)
    # Tag filters matching at most this many objects worldwide (per table) skip the geometry index: osm_pg.py
    osm_pg_tag_first_max: int = Field(100_000, ge=0)
    # show's energy lookup (energy.py, US power plants): one query per round on the same database; on timeout the
    # results are shown without capacities (a warning), never an error.
    energy_pg_timeout_s: float = Field(5, gt=0)

    # Nominatim usage policy: at most 1 request/s, a real User-Agent, cache results.
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    nominatim_min_interval_s: float = Field(1.0, ge=0)
    nominatim_timeout_s: float = Field(20, gt=0)

    wikidata_api_url: str = "https://www.wikidata.org/w/api.php"
    wikidata_sparql_url: str = "https://query.wikidata.org/sparql"
    wikidata_timeout_s: float = Field(65, gt=0)  # the query service stops queries at 60 s
    wikidata_max_rows: int = Field(500, ge=1)
    wikidata_count_max_items: int = Field(5000, ge=1)  # wikidata_count lists at most this many places per query

    # Microsoft Planetary Computer data API (anonymous). The NAIP mosaic is one registered search
    # (imagery.py); naip_since restricts it to recent campaigns.
    pc_data_url: str = "https://planetarycomputer.microsoft.com/api/data/v1"
    pc_timeout_s: float = Field(60, gt=0)
    pc_max_concurrency: int = Field(4, ge=1)
    naip_since: str = "2018-01-01"
    pc_stac_url: str = "https://planetarycomputer.microsoft.com/api/stac/v1"  # NAIP of a year (imagery._year_chip)

    # NAIP chips: `direct` = windowed COG reads with the footprint index (naip.py), `pc_tiler` = the data API above
    # (rate-limited per IP). docs/ms2/imagery.md.
    imagery_backend: Literal["direct", "pc_tiler"] = Field(
        "direct", validation_alias=AliasChoices("EARTHGREP_IMAGERY_BACKEND", "EARTHGREP_TOOLS_IMAGERY_BACKEND")
    )
    # Footprint index (`python -m earthgrep_tools build-naip-index`): downloaded once per process from naip_index_uri
    # into naip_index_dir (default: temp dir), or read from naip_index_path (laptops, tests). The file name is part of
    # every chip_id, so a new index never serves an old chip.
    naip_index_uri: str = "gs://earthgrep-dev-layers/imagery/naip-index/naip-2018-2023-20261020.parquet"
    naip_index_path: Path | None = None
    naip_index_dir: Path | None = None
    # SAS token: "auto" = anonymous reads (the container is public) and a token only after a refused read.
    naip_sas: Literal["auto", "always", "never"] = "auto"
    pc_sas_url: str = "https://planetarycomputer.microsoft.com/api/sas/v1"
    naip_read_threads: int = Field(32, ge=1)  # GDAL reads in flight per process (docs/imagery.md, speed)
    naip_timeout_s: float = Field(30, gt=0)  # per HTTP request inside GDAL (it retries 3 times itself)

    # Imagery router (sources.py): sources tried in order of resolution among those that cover the point's country;
    # a chip with less than imagery_min_coverage of its area filled sends the router on to the next source. A comma
    # list of source names; "ortho" stands for every national orthophoto source (ogc.py); "naip" alone gives the MS2
    # behaviour.
    imagery_sources: str = Field(
        "naip,ortho,cbers4a,esri,sentinel2",
        validation_alias=AliasChoices("EARTHGREP_IMAGERY_SOURCES", "EARTHGREP_TOOLS_IMAGERY_SOURCES"),
    )
    imagery_min_coverage: float = Field(0.9, ge=0, le=1)
    # Esri World Imagery (esri.py), used only with this on: non-commercial AC215 use, revisit before billing
    # (docs/imagery.md). Off, the router skips "esri" even though it is in imagery_sources.
    check_esri: bool = Field(False, validation_alias="AGENT_CHECK_ESRI")
    esri_tile_url: str = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile"
    esri_timeout_s: float = Field(20, gt=0)
    esri_max_concurrency: int = Field(8, ge=1)  # tile requests in flight per process
    # Esri World Imagery Wayback (esri.wayback_chip): the list of releases, with each one's tile and metadata URLs.
    wayback_config_url: str = "https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json"
    # Wayback metadata (a photo's capture date per release; up to 10 asked at once per chip): one attempt each with a
    # short timeout (live answers took 0.3-8 s, median 1.2 s, on 5 Nov 2026), a semaphore of their own (the tiles keep
    # esri_max_concurrency), and a per-process breaker: after wayback_breaker_failures failed requests in a row,
    # Wayback is skipped for wayback_breaker_s and the router falls back to Sentinel-2.
    wayback_metadata_timeout_s: float = Field(4, gt=0)
    wayback_metadata_concurrency: int = Field(10, ge=1)
    wayback_breaker_failures: int = Field(5, ge=1)
    wayback_breaker_s: float = Field(90, ge=0)
    # Faster Wayback (off by default; both measured on 130 Ontario places, experiments/imagery-year-speed): ask only
    # this many releases first (esri.first_round: the newest candidate and those released ~1 year after the year),
    # the rest only when needed; 0 asks all candidates at once, as the frontend does.
    wayback_first_releases: int = Field(0, ge=0, le=10)
    # Race for an older year's image (sources.routed_chip): Sentinel-2 starts together with Esri Wayback, and Wayback
    # is used only if it answers within this many seconds, else the Sentinel-2 image; 0 = off (Wayback, then
    # Sentinel-2 after it).
    imagery_year_race_s: float = Field(0, ge=0)

    # Sentinel-2 L2A (sentinel2.py): Element 84 Earth Search STAC, scenes of the last s2_lookback_days with at most
    # s2_max_cloud % cloud over the whole 110 km tile.
    s2_stac_url: str = "https://earth-search.aws.element84.com/v1"
    s2_max_cloud: float = Field(20, ge=0, le=100)
    s2_lookback_days: int = Field(548, ge=30)  # 18 months: a full leaf-on season everywhere
    s2_timeout_s: float = Field(30, gt=0)
    s2_max_concurrency: int = Field(8, ge=1)  # STAC searches in flight per process
    ortho_timeout_s: float = Field(30, gt=0)  # per request to a national orthophoto service (ogc.py)
    # Free keys of the orthophoto services that need one (ogc.OrthoSource.key); without a key the source is skipped.
    # Secrets earthgrep/shared/<NAME>, written into the stack's .env under these unprefixed names.
    dataforsyningen_token: SecretStr | None = Field(
        None, validation_alias=AliasChoices("DATAFORSYNINGEN_TOKEN", "EARTHGREP_DATAFORSYNINGEN_TOKEN")
    )
    mml_api_key: SecretStr | None = Field(None, validation_alias=AliasChoices("MML_API_KEY", "EARTHGREP_MML_API_KEY"))

    # CBERS-4A WPM 2 m for Brazil (cbers.py): INPE Brazil Data Cube STAC; no cloud cover in the metadata, so pixels
    # with every band >= cbers_cloud_min (bright grey) count as cloud.
    cbers_stac_url: str = "https://data.inpe.br/bdc/stac/v1"
    cbers_collection: str = "CB4A-WPM-PCA-FUSED-1"
    cbers_lookback_days: int = Field(365, ge=30)
    cbers_cloud_min: int = Field(215, ge=0, le=255)
    cbers_timeout_s: float = Field(30, gt=0)
    cbers_max_concurrency: int = Field(4, ge=1)  # STAC searches in flight per process
