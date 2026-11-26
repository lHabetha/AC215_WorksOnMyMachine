"""Hot and cold tiers of the search data (docs/hot-cold-tiers.md).

Hot regions live on the search box NVMe and answer at full speed: the countries in data/hot_countries.txt. Every
other region of the index is cold: still searchable, but its files live in S3 only, so a search there downloads what
it reads first and takes longer. Region ids are the index's: "US-MA", "CA-ON", or a whole country such as "BZ"; a
country's regions are its own id and every "<ISO2>-..." id.
"""

from functools import cache
from pathlib import Path

DATA_FILE = Path(__file__).parent / "data" / "hot_countries.txt"
# what the agent and the app tell the user about a search that touches cold regions
COLD_NOTE = "outside the default area: these places are read from slower storage, so the search takes longer"


@cache
def hot_countries() -> frozenset[str]:
    """ISO2 codes of the hot countries."""
    out = set()
    for line in DATA_FILE.read_text().splitlines():
        code = line.split("#", 1)[0].strip().upper()
        if code:
            out.add(code)
    return frozenset(out)


def country_of(region: str) -> str:
    """ "US-MA" -> "US", "BZ" -> "BZ"."""
    return region.split("-", 1)[0].upper()


def is_cold(region: str, hot: frozenset[str] | None = None) -> bool:
    """True for a region (or country code) of a country that is not hot. Ids that name no country ("ALL") are not."""
    code = country_of(region)
    return len(code) == 2 and code.isalpha() and code not in (hot_countries() if hot is None else hot)


def cold_regions(regions: list[str], hot: frozenset[str] | None = None) -> list[str]:
    """The cold ones of these region ids or country codes, in order."""
    return [r for r in regions if is_cold(r, hot)]
