"""National orthophoto sources of the imagery router (sources.py): open WMS and tile services, 0.1-0.5 m.

Each source is one row of ORTHO_SOURCES: the regions it covers (a country code or region ids of the index, e.g.
"DE-BY"), its typical resolution, licence, credit line and how to ask it for pixels:

- `wms`: one WMS 1.1.1 GetMap per chip. In EPSG:3857 the chip square is asked for directly (px x px); in a national
  grid (UTM, EPSG:2180, ...) the square's bounds in that grid are asked for and the answer is reprojected onto the
  chip's Mercator grid.
- `tiles`: an XYZ / WMTS / ArcGIS tile pyramid in Web Mercator (GoogleMapsCompatible). The zoom whose pixels are
  just finer than the chip's (capped at the service's `max_zoom`), the 1-16 tiles under the chip, stitched and
  resampled.
- `arcgis`: an ArcGIS MapServer `export` in EPSG:3857, one request per chip, like WMS.

No data: a 404 tile, a fully transparent or single-colour image, and pure white / pure black pixels (what these
services send outside their coverage) count as missing, so a chip on a border has coverage < 1 and the router goes
on to the next source. A WMS that answers 200 with an XML exception is a failed read.

All rows are open licences that allow commercial use, keeping chips and sending them to an LLM (docs/imagery.md);
endpoints and throughput measured 27 Oct 2026 (Project/imagery-tests/RESULTS.md, ortho-config.md).
"""

import asyncio
import base64
import io
import math
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import parse_qsl

import numpy as np

from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import BBox, Chip

R = 6378137.0
WORLD = 2 * math.pi * R  # Web Mercator width in metres
MAX_TILES = 16


@dataclass(frozen=True)
class OrthoSource:
    name: str
    areas: frozenset[str]  # country codes ("NL") or region ids ("DE-BY") it covers
    gsd_m: float  # typical native resolution
    kind: Literal["wms", "tiles", "arcgis"]
    url: str  # WMS base URL, tile URL template with {z} {x} {y}, or ArcGIS MapServer URL
    attribution: str
    licence: str
    layer: str = ""  # WMS layer
    crs: int = 3857  # WMS request CRS
    fmt: str = "image/jpeg"
    max_zoom: int = 18  # tiles
    tile_px: int = 256
    max_concurrency: int = 8  # requests in flight per process (polite; none of these publishes a limit)
    key: str = ""  # ToolSettings field holding the service's free key
    # how the key is sent: "basic" = HTTP Basic auth user name, "header" = the value of the key_header request header
    # (neither is ever in a URL, so never in a log line); "query" = the url's {key} is filled with it (for services that
    # take nothing else; redacted from error messages)
    key_auth: Literal["basic", "header", "query"] = "query"
    key_header: str = "token"


def _key(ctx: ToolContext, src: OrthoSource) -> str | None:
    """The source's key ("" if it needs none), None if it needs one and none is configured."""
    if not src.key:
        return ""
    secret = getattr(ctx.settings, src.key)
    return (secret.get_secret_value() or None) if secret else None  # an empty .env line counts as no key


def zoom_for(merc_res: float, tile_px: int, max_zoom: int) -> int:
    """Smallest zoom whose pixels are no coarser than merc_res (Mercator metres per output pixel), capped."""
    z = math.ceil(math.log2(WORLD / (tile_px * merc_res)) - 1e-9)
    return max(0, min(z, max_zoom))


def tiles_for(merc: BBox, z: int, tile_px: int = 256) -> tuple[list[tuple[int, int]], BBox, tuple[int, int]]:
    """(tile x/y under the chip, Mercator bounds of that block of tiles, (columns, rows))."""
    span = WORLD / 2**z
    x0 = math.floor((merc[0] + WORLD / 2) / span)
    x1 = math.floor((merc[2] + WORLD / 2) / span - 1e-9)
    y0 = math.floor((WORLD / 2 - merc[3]) / span)
    y1 = math.floor((WORLD / 2 - merc[1]) / span - 1e-9)
    xy = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    bounds = (x0 * span - WORLD / 2, WORLD / 2 - (y1 + 1) * span, (x1 + 1) * span - WORLD / 2, WORLD / 2 - y0 * span)
    return xy, bounds, (x1 - x0 + 1, y1 - y0 + 1)


def decode(content: bytes) -> np.ndarray | None:
    """RGBA uint8 of an image answer, alpha 0 on no-data (transparent, pure white, pure black); None if the whole
    image is no data or a single colour (a blank answer)."""
    from PIL import Image

    img = np.asarray(Image.open(io.BytesIO(content)).convert("RGBA")).copy()
    rgb = img[..., :3]
    blank = (rgb.min(axis=-1) >= 254) | (rgb.max(axis=-1) <= 1) | (img[..., 3] == 0)
    if blank.all() or (rgb.reshape(-1, 3).std(axis=0).max() < 0.5):
        return None
    img[..., 3] = np.where(blank, 0, 255)
    img[blank, :3] = 0
    return img


def warp(rgba: np.ndarray, src_bounds: BBox, src_crs: int, merc: BBox, px: int) -> np.ndarray:
    """An RGBA image covering src_bounds (in EPSG:src_crs) resampled onto the chip's px x px Mercator grid."""
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    from rasterio.warp import reproject

    h, w = rgba.shape[:2]
    out = np.zeros((4, px, px), np.uint8)
    reproject(
        rgba.transpose(2, 0, 1),
        out,
        src_transform=from_bounds(*src_bounds, w, h),
        src_crs=f"EPSG:{src_crs}",
        dst_transform=from_bounds(merc[0], merc[1], merc[2], merc[3], px, px),
        dst_crs="EPSG:3857",
        resampling=Resampling.bilinear,
        src_alpha=4,
        dst_alpha=4,
    )
    res = out.transpose(1, 2, 0).copy()
    a = res[..., 3] > 0
    res[..., 3] = np.where(a, 255, 0)
    res[~a, :3] = 0
    return res


def _is_image(r: Any) -> bool:
    return r.headers.get("content-type", "").startswith("image/")


def _auth(ctx: ToolContext, src: OrthoSource) -> dict[str, str]:
    """Request headers carrying the key, for key_auth="basic" or "header"."""
    key = _key(ctx, src)
    if not key or src.key_auth == "query":
        return {}
    if src.key_auth == "header":
        return {src.key_header: key}
    return {"Authorization": "Basic " + base64.b64encode(f"{key}:".encode()).decode()}


def _url(ctx: ToolContext, src: OrthoSource, **kw: int) -> str:
    key = _key(ctx, src) if src.key_auth == "query" else ""
    return src.url.format(key=key or "", **kw)


async def _get(ctx: ToolContext, src: OrthoSource, url: str, params: dict[str, Any] | None = None) -> bytes | None:
    """The image bytes, None on a 404 (no tile there); ToolError on anything else that is not an image."""
    if params is not None and "?" in url:  # httpx would drop the URL's own query (e.g. a token) when given params
        url, query = url.split("?", 1)
        params = dict(parse_qsl(query, keep_blank_values=True)) | params
    async with ctx.semaphore(f"ortho:{src.name}", src.max_concurrency):
        try:
            r = await ctx.request(
                f"ortho:{src.name}",
                "GET",
                url,
                params=params,
                headers=_auth(ctx, src),
                redact=(_key(ctx, src) or "") if src.key_auth == "query" else "",
                timeout_s=ctx.settings.ortho_timeout_s,
            )
        except ToolError as e:
            if e.status == 404:
                return None
            raise
    if not _is_image(r):
        raise ToolError("imagery", f"{src.name} answered {r.headers.get('content-type')}: {r.text[:200]}")
    return r.content


async def _wms(ctx: ToolContext, src: OrthoSource, merc: BBox, px: int) -> np.ndarray | None:
    from rasterio.warp import transform_bounds

    if src.crs == 3857:
        bounds, w, h = merc, px, px
    else:
        bounds = transform_bounds("EPSG:3857", f"EPSG:{src.crs}", *merc, densify_pts=21)
        side = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
        w = max(1, round(px * (bounds[2] - bounds[0]) / side))
        h = max(1, round(px * (bounds[3] - bounds[1]) / side))
    params = {
        "SERVICE": "WMS",
        "VERSION": "1.1.1",
        "REQUEST": "GetMap",
        "LAYERS": src.layer,
        "STYLES": "",
        "SRS": f"EPSG:{src.crs}",
        "BBOX": ",".join(f"{v:.3f}" for v in bounds),
        "WIDTH": w,
        "HEIGHT": h,
        "FORMAT": src.fmt,
    }
    content = await _get(ctx, src, _url(ctx, src), params)
    img = decode(content) if content else None
    if img is None:
        return None
    return img if src.crs == 3857 else warp(img, tuple(bounds), src.crs, merc, px)


async def _arcgis(ctx: ToolContext, src: OrthoSource, merc: BBox, px: int) -> np.ndarray | None:
    params = {
        "bbox": ",".join(f"{v:.3f}" for v in merc),
        "bboxSR": 3857,
        "imageSR": 3857,
        "size": f"{px},{px}",
        "format": "jpg" if "jpeg" in src.fmt else "png",
        "f": "image",
    }
    content = await _get(ctx, src, f"{_url(ctx, src)}/export", params)
    return decode(content) if content else None


async def _tiles(ctx: ToolContext, src: OrthoSource, merc: BBox, px: int) -> np.ndarray | None:
    z = zoom_for((merc[2] - merc[0]) / px, src.tile_px, src.max_zoom)
    xy, bounds, (cols, rows) = tiles_for(merc, z, src.tile_px)
    while len(xy) > MAX_TILES:  # a chip much larger than the zoom suggests: step out
        z -= 1
        xy, bounds, (cols, rows) = tiles_for(merc, z, src.tile_px)
    got = await asyncio.gather(*(_get(ctx, src, _url(ctx, src, z=z, x=x, y=y)) for x, y in xy))
    t = src.tile_px
    block = np.zeros((rows * t, cols * t, 4), np.uint8)
    x0, y0 = xy[0]
    any_data = False
    for (x, y), content in zip(xy, got, strict=True):
        img = decode(content) if content else None
        if img is None:
            continue
        if img.shape[:2] != (t, t):
            raise ToolError("imagery", f"{src.name} sent a {img.shape[1]}x{img.shape[0]} tile, expected {t}")
        r, c = (y - y0) * t, (x - x0) * t
        block[r : r + t, c : c + t] = img
        any_data = True
    if not any_data:
        return None
    return warp(block, bounds, 3857, merc, px)


async def chip(ctx: ToolContext, src: OrthoSource, lon: float, lat: float, size_m: float, px: int) -> Chip:
    """A chip from one orthophoto source; Chip with a reason when it has nothing here."""
    from PIL import Image

    from earthgrep_tools.imagery import _store, chip_square, get_chip

    cid = key_hash(src.name, round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), src.url, src.layer)
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    base: dict[str, Any] = {
        "chip_id": cid,
        "lon": lon,
        "lat": lat,
        "size_m": float(size_m),
        "px": px,
        "gsd_m": size_m / px,
        "source": src.name,
        "attribution": src.attribution,
    }
    key = _key(ctx, src)
    if key is None:
        return Chip(**base, reason=f"{src.name}: no API key configured ({src.key.upper()})")
    merc, _ = chip_square(lon, lat, size_m)
    read = {"wms": _wms, "tiles": _tiles, "arcgis": _arcgis}[src.kind]
    try:
        img = await read(ctx, src, merc, px)
    except ToolError as e:
        if key and key in str(e):  # never log or show a key that a URL in the message carries
            msg = str(e).removeprefix(f"{e.service}: ").replace(key, "***")
            raise ToolError(e.service, msg, e.status) from None
        raise
    except Exception as e:  # undecodable image, reprojection errors
        msg = f"{src.name}: {type(e).__name__}: {e}"
        raise ToolError("imagery", (msg.replace(key, "***") if key else msg)[:400]) from e
    if img is None:
        c = Chip(**base, reason=f"{src.name}: no imagery at this point")
        await _store(ctx, c)
        return c
    alpha = img[..., 3] > 0
    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgb, "RGB").save(buf, format="PNG")
    c = Chip(
        **base,
        png_bytes=buf.getvalue(),
        native_gsd_m=src.gsd_m,
        items=[src.layer or src.url.split("?")[0]],
        coverage=round(float(alpha.mean()), 4),
    )
    await _store(ctx, c)
    return c


def _de(land: str, url: str, layer: str, gsd: float, licence: str, credit: str) -> OrthoSource:
    """A German state's DOP WMS; every state serves EPSG:3857 (ortho-config.md)."""
    return OrthoSource(f"de_{land.lower()}", frozenset({f"DE-{land}"}), gsd, "wms", url, credit, licence, layer=layer)


CC_BY = "CC BY 4.0"
DL_BY = "dl-de/by-2-0"
DL_ZERO = "dl-de/zero-2-0"

# Every row answered real pixels at a test point on 27 Oct 2026 (Project/imagery-tests/RESULTS.md and
# ortho-config.json, which also has a GetMap example per row). max_zoom is the deepest level with imagery at every test
# point; a missing level is a 404 and falls through to the next source.
# Left out: Bremen (licence unclear).
ORTHO_SOURCES: tuple[OrthoSource, ...] = (
    OrthoSource(
        "ign_fr",
        frozenset({"FR", "GF"}),
        0.2,
        "tiles",
        "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=ORTHOIMAGERY.ORTHOPHOTOS"
        "&STYLE=normal&FORMAT=image/jpeg&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}",
        "© IGN, BD ORTHO (Géoplateforme)",
        "Licence Ouverte 2.0",
        max_zoom=19,
    ),
    OrthoSource(
        "pnoa_es",
        frozenset({"ES"}),
        0.25,
        "tiles",
        "https://www.ign.es/wmts/pnoa-ma?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=OI.OrthoimageCoverage"
        "&STYLE=default&FORMAT=image/jpeg&TILEMATRIXSET=GoogleMapsCompatible&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}",
        "PNOA cedido por © Instituto Geográfico Nacional de España",
        CC_BY,
        max_zoom=20,
    ),
    OrthoSource(
        "pdok_nl",
        frozenset({"NL"}),
        0.08,
        "tiles",
        "https://service.pdok.nl/hwh/luchtfotorgb/wmts/v1_0/Actueel_orthoHR/EPSG:3857/{z}/{x}/{y}.jpeg",
        "© Beeldmateriaal Nederland (PDOK)",
        CC_BY,
        max_zoom=20,
    ),
    OrthoSource(
        "swissimage_ch",
        frozenset({"CH"}),
        0.1,
        "tiles",
        "https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.swissimage/default/current/3857/{z}/{x}/{y}.jpeg",
        "© swisstopo (SWISSIMAGE)",
        "OGD swisstopo (free use with attribution)",
        max_zoom=20,
    ),
    OrthoSource(
        "basemap_at",
        frozenset({"AT"}),
        0.3,
        "tiles",
        "https://mapsneu.wien.gv.at/basemap/bmaporthofoto30cm/normal/google3857/{z}/{y}/{x}.jpeg",
        "Datenquelle: basemap.at",
        CC_BY,
        max_zoom=19,  # z20 only in Vienna
    ),
    OrthoSource(
        "cuzk_cz",
        frozenset({"CZ"}),
        0.25,
        "tiles",
        "https://ags.cuzk.cz/arcgis1/rest/services/ORTOFOTO_WM/MapServer/tile/{z}/{y}/{x}",
        "© ČÚZK",
        CC_BY,
        max_zoom=20,
    ),
    OrthoSource(
        # Needs the free MML API key (settings.mml_api_key). Tiles exist to z18, but z17 (~0.6 m) is about native.
        "mml_fi",
        frozenset({"FI"}),
        0.5,
        "tiles",
        "https://avoin-karttakuva.maanmittauslaitos.fi/avoin/wmts/1.0.0/ortokuva/default/WGS84_Pseudo-Mercator"
        "/{z}/{y}/{x}.jpg",
        "Contains data from the National Land Survey of Finland (Maanmittauslaitos), orthophotos",
        CC_BY,
        max_zoom=17,
        key="mml_api_key",
        key_auth="basic",  # MML takes the key as the Basic auth user name (maanmittauslaitos.fi/en/node/13473)
    ),
    OrthoSource(
        # Needs the free Dataforsyningen token (settings.dataforsyningen_token), sent as the "token" header (checked
        # 29 Oct 2026: 200 image/jpeg in Copenhagen; TILEMATRIX=DFD_GoogleMapsCompatible:16 instead of 16 is a 400).
        # Spring orthophotos ("Ortofoto foraar"), ~0.12 m; WMTS KVP only, tile matrix set DFD_GoogleMapsCompatible.
        "dfd_dk",
        frozenset({"DK"}),
        0.12,
        "tiles",
        "https://api.dataforsyningen.dk/orto_foraar_webm_DAF?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0"
        "&LAYER=orto_foraar_webm&STYLE=default&FORMAT=image/jpeg&TILEMATRIXSET=DFD_GoogleMapsCompatible"
        "&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}",
        "Contains data from Klimadatastyrelsen (Dataforsyningen), Ortofoto foraar",
        "Dataforsyningen terms for free data (attribution)",
        max_zoom=20,
        key="dataforsyningen_token",
        key_auth="header",
    ),
    OrthoSource(
        "lio_on",
        frozenset({"CA-ON"}),
        0.3,
        "tiles",
        "https://ws.lioservices.lrc.gov.on.ca/arcgis1071a/rest/services/LIO_Imagery/Ontario_Imagery_Web_Map_Service"
        "/MapServer/tile/{z}/{y}/{x}",
        "Contains information licensed under the Open Government Licence - Ontario",
        "OGL Ontario",
        max_zoom=18,  # Toronto has z19, the north only z18
    ),
    OrthoSource(
        "mrnf_qc",
        frozenset({"CA-QB"}),
        0.3,
        "tiles",
        "https://servicesmatriciels.mern.gouv.qc.ca/erdas-iws/ogc/wmts/Imagerie_Continue/Imagerie_GQ/default"
        "/GoogleMapsCompatibleExt2:epsg:3857/{z}/{y}/{x}.jpg",
        "© Gouvernement du Québec",
        CC_BY,
        max_zoom=19,  # z20 is upsampled
    ),
    OrthoSource(
        # WMS 1.1.1 in EPSG:2180 takes easting,northing bounds (in 1.3.0 the axes swap). No EPSG:3857 here.
        "gugik_pl",
        frozenset({"PL"}),
        0.25,
        "wms",
        "https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/HighResolution",
        "© GUGiK (geoportal.gov.pl)",
        "free reuse (Prawo geodezyjne i kartograficzne, art. 40a)",
        layer="Raster",
        crs=2180,
    ),
    OrthoSource(
        "omw_vl",
        frozenset({"BE-VlaamsGewest", "BE-BrusselsHoofdstedelijk"}),  # the Flemish mosaic covers Brussels too
        0.15,
        "wms",
        "https://geo.api.vlaanderen.be/omw/wms",
        "© Digitaal Vlaanderen",
        CC_BY,
        layer="OMWRGB25VL",
    ),
    OrthoSource(
        # CC BY 4.0 per the dataset record (geoportail.wallonie.be/catalogue/dfc9f3a2-adff-4b7f-ab77-8a890c4cabbb);
        # ORTHO_LAST is the newest campaign (spring 2026 per the service's "SPW (2026)" credit).
        "spw_wa",
        frozenset({"BE-WallonneGewest"}),
        0.25,
        "arcgis",
        "https://geoservices.wallonie.be/arcgis/rest/services/IMAGERIE/ORTHO_LAST/MapServer",
        "Source : Service public de Wallonie (SPW)",
        CC_BY,
    ),
    OrthoSource(
        "ide_uy",
        frozenset({"UY"}),
        0.5,  # resolution not stated; urban areas look sharper
        "wms",
        "https://mapas.ide.uy/geoserver-raster/ortofotos/ows",
        "© Infraestructura de Datos Espaciales de Uruguay",
        CC_BY,
        layer="ortofoto_nacional",
    ),
    _de("BB", "https://isk.geobasis-bb.de/mapproxy/dop20c/service/wms", "bebb_dop20c", 0.2, DL_BY, "© GeoBasis-DE/LGB"),
    _de("BE", "https://gdi.berlin.de/services/wms/truedop_2024", "truedop_2024", 0.2, DL_BY, "© GeoBasis-DE/SenSBW"),
    _de(
        "BW",
        "https://owsproxy.lgl-bw.de/owsproxy/ows/WMS_LGL-BW_ATKIS_DOP_20_C",
        "IMAGES_DOP_20_RGB",
        0.2,
        DL_BY,
        "© LGL, www.lgl-bw.de",
    ),
    _de(
        "BY",
        "https://geoservices.bayern.de/od/wms/dop/v1/dop40",
        "by_dop40c",
        0.4,
        CC_BY,
        "© Bayerische Vermessungsverwaltung",
    ),
    _de(
        "HE",
        "https://www.gds-srv.hessen.de/cgi-bin/lika-services/ogc-free-images.ows",
        "he_dop20_rgb",
        0.2,
        DL_ZERO,
        "© HVBG",
    ),
    _de(
        "HH",
        "https://geodienste.hamburg.de/wms_dop_zeitreihe_belaubt",
        "dop_zeitreihe_belaubt",
        0.2,
        DL_BY,
        "© Freie und Hansestadt Hamburg, LGV",
    ),
    _de("MV", "https://www.geodaten-mv.de/dienste/adv_dop", "mv_dop", 0.2, CC_BY, "© GeoBasis-DE/M-V"),
    _de("NI", "https://opendata.lgln.niedersachsen.de/doorman/noauth/dop_wms", "ni_dop20", 0.2, CC_BY, "LGLN (2026)"),
    _de("NW", "https://www.wms.nrw.de/geobasis/wms_nw_dop", "nw_dop_rgb", 0.1, DL_ZERO, "© Geobasis NRW"),
    _de("RP", "https://geo4.service24.rlp.de/wms/rp_dop20.fcgi", "rp_dop20", 0.2, DL_BY, "© GeoBasis-DE/LVermGeoRP"),
    _de(
        "SH",
        "https://dienste.gdi-sh.de/WMS_SH_DOP20col_OpenGBD",
        "sh_dop20_rgb",
        0.2,
        CC_BY,
        "© GeoBasis-DE/LVermGeo SH",
    ),
    _de("SL", "https://geoportal.saarland.de/freewms/dop2023", "sl_dop20_rgb", 0.2, DL_BY, "© GeoBasis DE/LVGL-SL"),
    _de("SN", "https://geodienste.sachsen.de/wms_geosn_dop-rgb/guest", "sn_dop_020", 0.2, DL_BY, "© GeoSN"),
    _de(
        "ST",
        "https://www.geodatenportal.sachsen-anhalt.de/wss/service/ST_LVermGeo_DOP_WMS_OpenData/guest",
        "lsa_lvermgeo_dop20_2",
        0.2,
        DL_BY,
        "© GeoBasis-DE/LVermGeo ST",
    ),
    _de("TH", "https://www.geoproxy.geoportal-th.de/geoproxy/services/DOP", "th_dop", 0.2, CC_BY, "© GDI-Th"),
)
