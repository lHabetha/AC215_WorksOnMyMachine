"""Esri World Imagery chips: where no NAIP or national orthophoto covers a point, before the Sentinel-2 fallback.

Linus's decision, 30 Oct 2026: non-commercial AC215 use, behind AGENT_CHECK_ESRI (ToolSettings.check_esri, off unless
set, on in infra/aws/app/dev.env); revisit before billing starts (docs/imagery.md). One chip's tiles per query, never
bulk, and chips only stay in the tools' 24 h chip cache like every other source.

The chip is cut from the tiles of the zoom that matches its pixel size. Esri answers tiles it has no picture for with
one grey "Map data not yet available" JPEG (the same bytes at every zoom and place, see the frontend's
lib/imageryFill.ts): then the chip steps down a zoom, and when even a zoom as coarse as Sentinel-2 has none, it reports
no imagery and the router goes on. native_gsd_m is the ground size of a tile pixel at the zoom used: the sharpest the
chip can be. Esri's own date for a place is not read, so `captured` stays None (no date in the prompt or the caps).

**A year** (`wayback_chip`, imagery_chip's `year`): Esri World Imagery Wayback, the archive of every World Imagery
release since Feb 2014 (same decision: per-query chips only). A release's name is not the photo's date (the "2017"
release near Worcester MA shows an April 2011 photo), so each release's metadata layer is asked for the real capture
date at the chip's centre (SRC_DATE, yyyymmdd), and a release counts only if that date is within models.year_window.
Which release wins is one rule shared with the frontend (see "Wayback" below and docs/imagery.md). Metadata requests
have their own short timeout, semaphore and a per-process circuit breaker, so a slow Esri makes the router fall back
to Sentinel-2 quickly instead of holding the tile semaphore or waiting like a rate limit. All checked live 5 Nov 2026:
the release list (`wayback_config_url`: itemTitle with the release date, itemURL .../tile/{num}/{level}/{row}/{col},
metadataLayerUrl), the metadata layers (layer k answers zoom 23 - k: layer 5 gave the z18-19 photo, layer 6 the z14-17
one), and the tiles (a release that did not change a tile answers 301 to the one that did; the sea answers 404).
"""

import asyncio
import hashlib
import io
import math
import re
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np

from earthgrep.runlog import get_logger
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import ESRI_ATTRIBUTION, Chip, encode_rgb, in_year_window, year_window
from earthgrep_tools.ogc import decode, tiles_for, warp, zoom_for

log = get_logger("tools")
TILE_PX = 256
MAX_ZOOM = 19
MAX_TILES = 36  # one chip: 900 m at 512 px needs 25 tiles at the zoom that matches it
MERC_RES_Z0 = 156_543.03392  # Web Mercator metres per pixel at zoom 0
COARSEST_M = 8.0  # stop stepping down here: Sentinel-2 (10 m) is as good and has a date
PLACEHOLDER_BYTES = 2521
PLACEHOLDER_SHA256 = "9eafd300d61393184a4abc1d458564cfd1cd9b6f9c4e9c74687045c0a0e5b858"
PLACEHOLDER_GREY = 204


def ground_res_m(z: int, lat: float) -> float:
    return MERC_RES_Z0 / 2**z * math.cos(math.radians(lat))


def is_placeholder(data: bytes) -> bool:
    """The grey tile by its bytes; a small tile that is not is checked for a flat grey border (a changed one)."""
    if len(data) == PLACEHOLDER_BYTES and hashlib.sha256(data).hexdigest() == PLACEHOLDER_SHA256:
        return True
    if len(data) >= 4096:
        return False
    from PIL import Image

    a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).astype(int)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    return bool(
        (np.abs(edge[:, 0] - PLACEHOLDER_GREY) <= 3).all()
        and (np.abs(edge[:, 1] - edge[:, 0]) <= 2).all()
        and (np.abs(edge[:, 2] - edge[:, 0]) <= 2).all()
    )


async def _tile(ctx: ToolContext, z: int, x: int, y: int, base: str | None = None) -> bytes | None:
    """One tile (of World Imagery, or of the Wayback release at `base`); None for the placeholder or a missing tile."""
    s = ctx.settings
    async with ctx.semaphore("esri", s.esri_max_concurrency):
        try:
            r = await ctx.request("esri", "GET", f"{base or s.esri_tile_url}/{z}/{y}/{x}", timeout_s=s.esri_timeout_s)
        except ToolError as e:
            if e.status == 404:
                return None
            raise
    return None if is_placeholder(r.content) else r.content


async def _read(ctx: ToolContext, merc: Any, px: int, lat: float, base: str | None = None) -> tuple[Any, int] | None:
    """(RGBA chip, zoom) from the sharpest zoom with imagery on every tile of the chip, None if no zoom has."""
    z = zoom_for((merc[2] - merc[0]) / px, TILE_PX, MAX_ZOOM)
    while ground_res_m(z, lat) < COARSEST_M:
        xy, bounds, (cols, rows) = tiles_for(merc, z, TILE_PX)
        if len(xy) > MAX_TILES:
            z -= 1
            continue
        mid = xy[len(xy) // 2]
        probe = await _tile(ctx, z, *mid, base)  # one tile first: most places need several zooms' worth of grey skipped
        if probe is None:
            z -= 1
            continue
        rest = [t for t in xy if t != mid]
        got = dict(zip(rest, await asyncio.gather(*(_tile(ctx, z, x, y, base) for x, y in rest)), strict=True)) | {
            mid: probe
        }
        images = {t: decode(v) for t, v in got.items() if v}
        if len(images) < len(xy) or any(v is None for v in images.values()):  # part grey or blank: one zoom coarser
            z -= 1
            continue
        block = np.zeros((rows * TILE_PX, cols * TILE_PX, 4), np.uint8)
        x0, y0 = xy[0]
        for (x, y), image in images.items():
            if image is not None:
                r, c = (y - y0) * TILE_PX, (x - x0) * TILE_PX
                block[r : r + TILE_PX, c : c + TILE_PX] = image
        return warp(block, bounds, 3857, merc, px), z
    return None


def _base(cid: str, lon: float, lat: float, size_m: float, px: int) -> dict[str, Any]:
    return {
        "chip_id": cid, "lon": lon, "lat": lat, "size_m": float(size_m), "px": px, "gsd_m": size_m / px,
        "source": "esri", "attribution": ESRI_ATTRIBUTION,
    }  # fmt: skip


async def _cut(ctx: ToolContext, merc: Any, px: int, lat: float, tiles: str | None = None) -> tuple[Any, int] | None:
    try:
        return await _read(ctx, merc, px, lat, tiles)
    except ToolError:
        raise
    except Exception as e:  # undecodable tile, reprojection errors
        raise ToolError("imagery", f"esri: {type(e).__name__}: {e}"[:400]) from e


async def _done(ctx: ToolContext, base: dict[str, Any], img: Any, z: int, item: str, captured: date | None) -> Chip:
    from earthgrep_tools.imagery import _store

    alpha = img[..., 3] > 0
    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    c = Chip(
        **base, png_bytes=encode_rgb(rgb), native_gsd_m=round(ground_res_m(z, base["lat"]), 2), items=[item],
        coverage=round(float(alpha.mean()), 4), captured=captured,
    )  # fmt: skip
    await _store(ctx, c)
    return c


async def _none(ctx: ToolContext, base: dict[str, Any], reason: str) -> Chip:
    from earthgrep_tools.imagery import _store

    c = Chip(**base, reason=reason)
    await _store(ctx, c)
    return c


async def chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
    """A chip from Esri World Imagery; Chip with a reason when it has only the placeholder here."""
    from earthgrep_tools.imagery import chip_square, get_chip

    cid = key_hash("esri", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px))
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    base = _base(cid, lon, lat, size_m, px)
    got = await _cut(ctx, chip_square(lon, lat, size_m)[0], px, lat)
    if got is None:
        return await _none(ctx, base, "esri: no imagery at this point (placeholder tiles)")
    return await _done(ctx, base, got[0], got[1], f"World_Imagery z{got[1]}", None)


# ---- Wayback: the release whose photo at the point is from the year asked for ------------------------------------
#
# The rule, the same in the frontend's lib/wayback.ts (docs/imagery.md, "Which Wayback release"): ask the first
# release of each quarter of the year and of the next year, and of each half of the year after (at most 10, all at
# once), for the photo at the point rounded to 0.001 deg (~100 m); of the photos captured within +-1 year of the year,
# the one captured closest to 1 July of the year wins, a tie (the same photo in several releases) the newer release.
# Every candidate is asked, so nothing is assumed about how photos change from one release to the next.

WAYBACK_SOURCE = (
    "Esri, DigitalGlobe, Earthstar Geographics, CNES/Airbus DS, USDA FSA, USGS, Aerogrid, IGN, IGP, and the GIS User "
    "Community"
)  # the copyrightText of the releases' metadata services (the same 2018-2026; Esri's "Geograpics" typo fixed)
POINT_DP = 3  # metadata asked at the point rounded to 0.001 deg (~100 m), as the frontend does: answers are shared


@dataclass(frozen=True)
class Release:
    num: int  # the release number in its tile URL (not in date order)
    day: date  # the release date (its title: "World Imagery (Wayback 2014-02-20)")
    tiles: str  # .../MapServer/tile/{num}: + /{z}/{y}/{x}
    metadata: str  # .../World_Imagery_Metadata_2014_r01/MapServer


def wayback_attribution(rel: Release | None = None) -> str:
    """The credit of a Wayback chip, worded as the frontend's waybackCredit (not the live World Imagery credit)."""
    release = f", release {rel.day.isoformat()}" if rel else ""
    return f"Imagery: Esri World Imagery Wayback{release}. Source: {WAYBACK_SOURCE}"


_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})")


def parse_releases(config: dict[str, Any]) -> list[Release]:
    """The releases of waybackconfig.json, oldest first; entries without a date, tile URL or metadata are skipped."""
    out = []
    for num, v in config.items():
        m, url, meta = _DAY.search(str(v.get("itemTitle", ""))), str(v.get("itemURL", "")), v.get("metadataLayerUrl")
        if m and "/{level}" in url and meta and str(num).isdigit():
            out.append(Release(int(num), date.fromisoformat(m[1]), url.split("/{level}")[0], str(meta).rstrip("/")))
    return sorted(out, key=lambda r: (r.day, r.num))


class WaybackUnavailable(ToolError):
    """Wayback's metadata or release list did not answer (timeout, 5xx, 429, an ArcGIS error): the source failed and
    the router goes on to the next one. The message never says "429" or "rate limit", so sources.routed_chip does not
    take it for a rate limit (that would make the caller wait for Esri instead of falling back)."""

    def __init__(self, message: str) -> None:
        super().__init__("esri", f"wayback: {message}", None)


class Breaker:
    """Per process: after `failures` failed Wayback metadata requests in a row, Wayback is skipped for `cooldown_s`
    (the router falls back at once instead of waiting on a slow Esri). A success closes it; after the cool-down one
    more failure opens it again."""

    def __init__(self) -> None:
        self.failed = 0
        self.until = 0.0

    def is_open(self) -> bool:
        return time.monotonic() < self.until

    def ok(self) -> None:
        self.failed = 0

    def fail(self, failures: int, cooldown_s: float) -> None:
        self.failed += 1
        if self.failed >= failures:
            if not self.is_open():
                log.warning("wayback skipped", extra={"failed": self.failed, "cooldown_s": cooldown_s})
            self.until = time.monotonic() + cooldown_s

    def reset(self) -> None:
        self.failed, self.until = 0, 0.0


BREAKER = Breaker()


async def _meta_get(ctx: ToolContext, url: str, what: str, **kw: Any) -> dict[str, Any]:
    """A Wayback config/metadata JSON: one attempt with the short metadata timeout, under the metadata semaphore
    (never the tiles' one). Any failure is a WaybackUnavailable and counts for the breaker."""
    s = ctx.settings
    if BREAKER.is_open():
        raise WaybackUnavailable(f"skipped for now after {BREAKER.failed} failed metadata requests in a row")
    try:
        async with ctx.semaphore("esri-metadata", s.wayback_metadata_concurrency):
            r = await ctx.request("esri", "GET", url, timeout_s=s.wayback_metadata_timeout_s, attempts=1, **kw)
        d = r.json()
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
        if "error" in d:  # ArcGIS answers errors with HTTP 200
            raise ValueError(str(d["error"])[:200])
    except (ToolError, ValueError) as e:
        BREAKER.fail(s.wayback_breaker_failures, s.wayback_breaker_s)
        why = "too many requests" if isinstance(e, ToolError) and e.status == 429 else type(e).__name__
        raise WaybackUnavailable(f"{what} did not answer ({why})") from e
    BREAKER.ok()
    return d


async def releases(ctx: ToolContext) -> list[Release]:
    s = ctx.settings
    key = key_hash("wayback-config", s.wayback_config_url)
    hit = await ctx.cache.get_json("esri", key)
    if hit is None:
        hit = await _meta_get(ctx, s.wayback_config_url, "the release list")
        await ctx.cache.set_json("esri", key, hit)
    return parse_releases(hit)


def metadata_layer(z: int) -> int:
    """A release's metadata layer for map zoom z: layer 0 is the 1.9 cm one (z23), layer 13 the 150 m one."""
    return max(0, min(13, 23 - z))


def rounded(v: float) -> float:
    """A coordinate rounded to POINT_DP decimals, as the frontend's Number(v.toFixed(3))."""
    return float(f"{v:.{POINT_DP}f}")


async def captured_at(ctx: ToolContext, rel: Release, z: int, lon: float, lat: float) -> date | None:
    """The capture date of the release's photo at the point (rounded to ~100 m) and zoom (SRC_DATE), None where it
    has none. Raises WaybackUnavailable when the metadata service does not answer (nothing is cached then)."""
    layer = metadata_layer(z)
    lon, lat = rounded(lon), rounded(lat)
    key = key_hash("wayback-date", rel.metadata, layer, lon, lat)
    hit = await ctx.cache.get_json("esri", key)
    if hit is None:
        params = {
            "geometry": f"{lon:.5f},{lat:.5f}", "geometryType": "esriGeometryPoint", "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects", "outFields": "SRC_DATE", "returnGeometry": "false", "f": "json",
        }  # fmt: skip
        d = await _meta_get(ctx, f"{rel.metadata}/{layer}/query", f"release {rel.day} metadata", params=params)
        feats = d.get("features") or []
        hit = {"src_date": (feats[0].get("attributes") or {}).get("SRC_DATE") if feats else None}
        await ctx.cache.set_json("esri", key, hit)
    v = str(hit.get("src_date") or "")
    try:
        return date(int(v[:4]), int(v[4:6]), int(v[6:8])) if len(v) == 8 else None
    except ValueError:
        return None


def _month(y: int, m: int) -> date:
    return date(y + (m - 1) // 12, (m - 1) % 12 + 1, 1)


def candidates(rels: list[Release], year: int) -> list[Release]:
    """The releases asked for a year's photo (`rels` oldest first): the first release of each quarter of the year and
    of the next year, and of each half of the year after (a photo is published months to ~2 years after it is
    taken), so at most 10. The frontend's candidates() picks the same."""
    spans = [(_month(y, m), _month(y, m + 3)) for y in (year, year + 1) for m in (1, 4, 7, 10)]
    spans += [(_month(year + 2, m), _month(year + 2, m + 6)) for m in (1, 7)]
    out = []
    for lo, hi in spans:
        hit = next((r for r in rels if lo <= r.day < hi), None)
        if hit is not None:
            out.append(hit)
    return out


def closest(year: int, probes: list[tuple[Release, date | None]]) -> tuple[Release, date] | None:
    """Of the photos captured within +-1 year of `year` (models.year_window), the one captured closest to 1 July of
    the year; a tie goes to the newer release. The frontend's closest() picks the same."""
    mid = date(year, 7, 1)
    ok = [(rel, d) for rel, d in probes if d is not None and in_year_window(d, year)]
    if not ok:
        return None
    return max(ok, key=lambda p: (-abs((p[1] - mid).days), p[0].day, p[0].num))


FIRST_ROUND_LAG_DAYS = 365  # photos usually reach a release about a year after they are taken (Worcester: 9-20 mo)


def first_round(cands: list[Release], year: int, n: int) -> list[Release]:
    """The candidates asked first when wayback_first_releases = n > 0: the newest candidate (it tells whether any
    newer photo exists at all), then the n - 1 released closest to FIRST_ROUND_LAG_DAYS after 1 July of the year.
    n = 0, or n >= the number of candidates: all of them, as the frontend asks."""
    if n <= 0 or n >= len(cands):
        return cands
    target = date(year, 7, 1) + timedelta(days=FIRST_ROUND_LAG_DAYS)
    newest, rest = cands[-1], cands[:-1]
    near = sorted(rest, key=lambda r: (abs((r.day - target).days), -r.day.toordinal()))[: n - 1]
    return [r for r in cands if r is newest or r in near]  # in release order


async def _probe(
    ctx: ToolContext, rels: list[Release], z: int, lon: float, lat: float
) -> list[tuple[Release, date | None]]:
    """(release, its photo's date) for each release whose metadata answered, all asked at once."""
    got = await asyncio.gather(*(captured_at(ctx, r, z, lon, lat) for r in rels), return_exceptions=True)
    probes: list[tuple[Release, date | None]] = []
    for r, d in zip(rels, got, strict=True):
        if isinstance(d, WaybackUnavailable):
            continue
        if isinstance(d, BaseException):
            raise d
        probes.append((r, d))
    return probes


async def pick_release(
    ctx: ToolContext, rels: list[Release], z: int, lon: float, lat: float, year: int
) -> tuple[tuple[Release, date] | None, int]:
    """(The release the rule picks with its photo's date, or None; how many candidates did not answer). By default
    all candidates are asked at once (bounded by the metadata semaphore); one that does not answer is left out, as in
    the frontend. Raises WaybackUnavailable when none answered.

    With wayback_first_releases = n (off: 0), only first_round's n candidates are asked first: a photo within the
    year's window among them is taken (the closest to 1 July among those asked, so it can be another release, or
    another photo, than the frontend's pick); if the newest candidate's photo is older than the window, older releases
    are not asked (WaybackUnavailable: the router falls back and nothing is cached, since an older release could in
    rare cases show a newer photo); otherwise the other candidates are asked and the rule runs on all answers."""
    cands = candidates(rels, year)
    first = first_round(cands, year, ctx.settings.wayback_first_releases)
    probes = await _probe(ctx, first, z, lon, lat)
    if len(first) < len(cands):
        pick = closest(year, probes)
        if pick is not None:
            return pick, len(first) - len(probes)
        lo, hi = year_window(year)
        newest = next((d for r, d in probes if r is cands[-1]), None)
        if newest is not None and newest < lo:
            raise WaybackUnavailable(
                f"the newest release has a photo of {newest} here, none from {lo.year}-{hi.year} expected in older "
                f"ones (asked {len(first)} of {len(cands)} releases)"
            )
        probes += await _probe(ctx, [r for r in cands if r not in first], z, lon, lat)
    if cands and not probes:
        raise WaybackUnavailable(f"none of the {len(cands)} releases' metadata answered")
    return closest(year, probes), len(cands) - len(probes)


async def wayback_chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, year: int) -> Chip:
    """A chip from the Wayback release the rule above picks for `year`; `captured` is its photo's date. Chip with a
    reason when no release has a photo within a year; WaybackUnavailable (the router falls back, nothing cached) when
    Esri's metadata did not answer well enough to say."""
    from earthgrep_tools.imagery import chip_square, get_chip

    cid = key_hash("wayback", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), year)
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    if BREAKER.is_open():
        raise WaybackUnavailable(f"skipped for now after {BREAKER.failed} failed metadata requests in a row")
    base = _base(cid, lon, lat, size_m, px) | {"attribution": wayback_attribution()}
    lo, hi = year_window(year)
    merc, _ = chip_square(lon, lat, size_m)
    z0 = zoom_for((merc[2] - merc[0]) / px, TILE_PX, MAX_ZOOM)
    pick, missing = await pick_release(ctx, await releases(ctx), z0, lon, lat, year)
    if pick is None:
        if missing:  # the releases that did not answer may hold one
            raise WaybackUnavailable(f"no photo from {lo.year}-{hi.year} in the releases that answered")
        return await _none(ctx, base, f"esri wayback: no release with a photo from {lo.year}-{hi.year} here")
    rel, captured = pick
    base["attribution"] = wayback_attribution(rel)
    got = await _cut(ctx, merc, px, lat, rel.tiles)
    if got is None:
        return await _none(ctx, base, f"esri wayback {rel.day}: no imagery at this point (placeholder tiles)")
    img, z = got
    if z != z0:  # a coarser zoom than the one whose date was read can show another photo
        captured = await captured_at(ctx, rel, z, lon, lat)
        if captured is None or not in_year_window(captured, year):
            return await _none(ctx, base, f"esri wayback {rel.day}: the photo at zoom {z} is from {captured}")
    return await _done(ctx, base, img, z, f"Wayback {rel.day.isoformat()} (release {rel.num}) z{z}", captured)
