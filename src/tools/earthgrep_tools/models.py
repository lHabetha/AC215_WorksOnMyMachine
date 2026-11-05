"""Typed results of the tools (pydantic). Every result carries the attribution its source requires."""

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

OSM_ATTRIBUTION = "© OpenStreetMap contributors (ODbL)"
NOMINATIM_ATTRIBUTION = "Geocoding: Nominatim, data © OpenStreetMap contributors (ODbL)"
WIKIDATA_ATTRIBUTION = "Wikidata (CC0)"
NAIP_ATTRIBUTION = (
    "Imagery: USDA Farm Service Agency, National Agriculture Imagery Program (public domain), "
    "via Microsoft Planetary Computer"
)

# Copernicus Sentinel data licence: free, full and open, commercial use allowed; this credit line with the year.
S2_ATTRIBUTION = (
    "Contains modified Copernicus Sentinel data {year} (Sentinel-2 L2A, via Element 84 Earth Search on AWS)"
)

ESRI_ATTRIBUTION = "Imagery: Esri, Vantor, Earthstar Geographics, and the GIS User Community"

BBox = tuple[float, float, float, float]  # west, south, east, north (WGS84)

# A chip asked for a year (imagery_chip(year=...)) must have been captured within this many years of it (Linus, 4 Nov
# 2026: pick images by their real capture date, within +-1 year; Esri's "2017" release near Worcester is from 2011).
YEAR_SLACK = 1


def year_window(year: int) -> tuple[date, date]:
    """First and last capture day an image for `year` may have."""
    return date(year - YEAR_SLACK, 1, 1), date(year + YEAR_SLACK, 12, 31)


def in_year_window(captured: date | None, year: int) -> bool:
    lo, hi = year_window(year)
    return captured is not None and lo <= captured <= hi


class Place(BaseModel):
    osm_id: str  # "way/123456" (type/id: OSM ids are only unique per type)
    osm_type: Literal["node", "way", "relation"]
    name: str | None
    tags: dict[str, str]
    lon: float  # centre (Overpass `out center`; for polygons the bbox centre, which can lie outside a concave shape)
    lat: float
    kind: Literal["polygon", "line", "point"]  # point = an OSM node: no outline, only a location
    geometry: dict[str, Any] | None = None  # GeoJSON Polygon/MultiPolygon, simplified to <= 200 vertices
    area_m2: float | None = None  # geodesic area of the full-resolution outline
    region: str | None = None  # state id ("US-MA") of the centre, None outside every state

    @property
    def url(self) -> str:
        return f"https://www.openstreetmap.org/{self.osm_id}"


class OsmFindResult(BaseModel):
    places: list[Place]
    total: int  # matching elements found in the scanned area, before the limit
    sampled: bool  # total > limit: places is a random sample (polygons first)
    complete: bool  # the whole requested area was scanned (False when a CONUS-wide search was capped)
    filters: list[str]  # the tag filters as Overpass QL (the PostGIS backend translates the same filters to SQL)
    area: str  # "US-MA", "bbox", or "CONUS"
    endpoint: str | None  # Overpass server that answered the first query (None if all from cache), or postgis://host/db
    notes: list[str] = Field(default_factory=list)
    ms: int = 0
    attribution: str = OSM_ATTRIBUTION
    backend: Literal["overpass", "postgis"] = "overpass"  # who answered
    fallback: str | None = None  # set when the PostGIS backend was chosen but could not be used (Overpass answered)

    @property
    def n_polygons(self) -> int:
        return sum(p.kind == "polygon" for p in self.places)

    def summary(self) -> str:
        """One line for the `tool` event ("Found 37 OSM places in US-MA, returned 20: 18 outlines, 2 points")."""
        n = len(self.places)
        pts = sum(p.kind == "point" for p in self.places)
        s = f"Found {self.total} OSM places in {self.area}"
        if not self.complete:
            s += " (part of the area scanned)"
        s += f", returned {n}{' (random sample)' if self.sampled else ''}: {self.n_polygons} outlines, {pts} points"
        if self.fallback:
            s += " [PostGIS unavailable, answered by Overpass]"
        return s


class GeocodeResult(BaseModel):
    name: str
    display_name: str
    lon: float
    lat: float
    bbox: BBox
    region_id: str | None  # "US-MA"; None outside every state
    osm_id: str | None  # "relation/606926"
    category: str | None  # Nominatim category/type, e.g. "boundary/administrative"
    attribution: str = NOMINATIM_ATTRIBUTION


class WikidataItem(BaseModel):
    qid: str | None  # "Q1048525"
    label: str | None
    description: str | None = None
    lon: float | None = None  # P625 coordinate location, when present (Earth only)
    lat: float | None = None
    values: dict[str, str] = Field(default_factory=dict)  # SPARQL: every bound variable as a string

    @property
    def url(self) -> str | None:
        return f"https://www.wikidata.org/wiki/{self.qid}" if self.qid else None


class WikidataResult(BaseModel):
    items: list[WikidataItem]
    columns: list[str] = Field(default_factory=list)
    truncated: bool = False  # more rows existed than were returned
    attribution: str = WIKIDATA_ATTRIBUTION


class WikidataPlace(BaseModel):
    """A Wikidata item with its location and its OpenStreetMap element (P402 relation, P10689 way, P11693 node)."""

    qid: str
    label: str | None = None
    lon: float | None = None
    lat: float | None = None
    osm_relation: int | None = None
    osm_way: int | None = None
    osm_node: int | None = None

    @property
    def osm_id(self) -> str | None:
        """ "relation/123" (as Place.osm_id), preferring the relation, then the way, then the node."""
        for kind, v in (("relation", self.osm_relation), ("way", self.osm_way), ("node", self.osm_node)):
            if v is not None:
                return f"{kind}/{v}"
        return None


class WikidataCount(BaseModel):
    """How many items of a class Wikidata knows in a region, and the ones it could place there."""

    class_qid: str
    region: str  # index region id ("US-MA") or ISO2 country ("NL")
    country_qid: str | None
    count: int  # in the region; an estimate when exact is False
    exact: bool
    method: Literal["country", "bbox"]  # P17 = the country, or the region's bbox + its outline
    in_bbox: int | None = None  # method bbox: items with coordinates in the region's bbox
    with_osm: int = 0  # of `places`, how many have an OSM element
    places: list[WikidataPlace] = Field(default_factory=list)  # in the region, at most wikidata_count_max_items
    truncated: bool = False  # more places existed than were listed
    notes: list[str] = Field(default_factory=list)
    ms: int = 0
    attribution: str = WIKIDATA_ATTRIBUTION


JPEG_QUALITY = 85  # chips are photos: ~58 KB and ~1 ms of CPU at 512 px, vs ~420 KB and ~90 ms as PNG


def encode_rgb(rgb: Any) -> bytes:
    """A chip's image bytes from an RGB uint8 array (h, w, 3): JPEG (experiments/imagery-speed, 29 Oct 2026)."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(rgb, "RGB").save(buf, format="JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def image_type(data: bytes) -> str:
    """Media type of chip bytes: JPEG since 29 Oct 2026, PNG before (still in the 24 h cache after a deploy)."""
    return "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"


class Chip(BaseModel):
    """An aerial or satellite image chip, north up, square on the ground (Web Mercator crop). png_bytes is None when
    no imagery covers the point; `reason` then says why. `source` names the imagery router's source (sources.py)."""

    chip_id: str
    lon: float
    lat: float
    size_m: float  # edge length on the ground
    px: int
    gsd_m: float  # ground size of one output pixel = size_m / px
    png_bytes: bytes | None = Field(default=None, repr=False)
    reason: str | None = None
    source: str = "naip"
    captured: date | None = None  # acquisition date of the (first) image used
    native_gsd_m: float | None = None  # resolution of that image (NAIP 0.3, 0.6 or 1.0 m; Sentinel-2 10 m)
    items: list[str] = Field(default_factory=list)  # ids of the source's items that were cropped
    coverage: float = 0.0  # share of the chip with imagery (1.0 = full)
    attribution: str = NAIP_ATTRIBUTION

    @property
    def ok(self) -> bool:
        return self.png_bytes is not None
