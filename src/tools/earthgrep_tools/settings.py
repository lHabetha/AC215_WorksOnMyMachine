"""Settings of the tools library, from EARTHGREP_TOOLS_* environment variables (REDIS_URL is shared with the stack).

Endpoints and limits measured on 20 Oct 2026 are in docs/ms2/tools.md.
"""

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

USER_AGENT = "earthgrep/0.1 (linus@earthgrep.com)"  # docs/ms2/agent-contracts.md: on every outside request


class ToolSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EARTHGREP_TOOLS_", env_file=".env", extra="ignore", frozen=True)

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

    # Nominatim usage policy: at most 1 request/s, a real User-Agent, cache results.
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    nominatim_min_interval_s: float = Field(1.0, ge=0)
    nominatim_timeout_s: float = Field(20, gt=0)

    wikidata_api_url: str = "https://www.wikidata.org/w/api.php"
    wikidata_sparql_url: str = "https://query.wikidata.org/sparql"
    wikidata_timeout_s: float = Field(65, gt=0)  # the query service stops queries at 60 s
    wikidata_max_rows: int = Field(500, ge=1)

    # Microsoft Planetary Computer data API (anonymous). The NAIP mosaic is one registered search
    # (imagery.py); naip_since restricts it to recent campaigns.
    pc_data_url: str = "https://planetarycomputer.microsoft.com/api/data/v1"
    pc_timeout_s: float = Field(60, gt=0)
    pc_max_concurrency: int = Field(4, ge=1)
    naip_since: str = "2018-01-01"
