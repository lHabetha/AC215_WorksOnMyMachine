"""Assessor mode API (docs/assessor/CONTRACT.md): everything under /api/v1/assessor, signed-in users with a verified
email only. The release comes from earthgrep_api.assessor_release (loaded in the background; 503
assessor_unavailable until it is there or when none is configured), reviews from earthgrep_api.assessor_reviews.

SQLite work runs in the thread pool (the store keeps one read-only connection per thread), never on the event loop.
"""

import asyncio
import csv
import hashlib
import io
import json
import re
from collections.abc import Callable, Iterator, Sequence
from enum import Enum
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from earthgrep.assessor.question import REVIEWS, AreaFilters, AreaReader
from earthgrep.assessor.schema import AFTER_YEAR, ATTRIBUTION, BEFORE_YEAR, KIND_LABELS, confidence_label
from earthgrep.assessor.store import Filters, ReleaseStore, focus_box
from earthgrep.runlog import get_logger
from earthgrep_api.assessor_check import AiChecker, CheckError, CheckResult, ViewPair
from earthgrep_api.assessor_llm import ClaudeAreaReader, Vocab
from earthgrep_api.assessor_release import AssessorRelease, ReleaseError
from earthgrep_api.assessor_reviews import NOTE_MAX, Review, ReviewStatus, ReviewStore
from earthgrep_api.errors import ApiError
from earthgrep_api.models import ErrorResponse
from earthgrep_api.session import Caller, require_session

log = get_logger("api.assessor")
PREFIX = "/assessor"
ERR = {"model": ErrorResponse, "description": "Error"}
COMMON_ERR: dict[int | str, dict[str, Any]] = {401: ERR, 403: ERR, 422: ERR, 503: ERR}
FT_PER_M = 3.280839895013123
_ID_RX = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_CSV_RISK = ("=", "+", "-", "@", "\t", "\r")
LoggedIn = Annotated[Caller, Depends(require_session)]
ClientHeader = Annotated[str, Header(alias="X-Earthgrep-Client", examples=["web/1"])]
ParcelId = Annotated[str, Path(min_length=1, max_length=64, examples=["F_977391_2719529"])]


# ---- models (contract types) -----------------------------------------------------------------------------------------


class AssessorYear(BaseModel):
    year: int
    label: str


class AssessorTown(BaseModel):
    id: int
    name: str
    fy: int | None
    parcels: int
    checked: int = Field(description="Properties that were checked as a whole")
    spot_checked: int = Field(default=0, description="Only single spots were checked there, not whole properties")
    changed: int
    unsure: int
    bbox: list[float] = Field(description="[west, south, east, north], WGS84")
    villages: list[str]


class AssessorKind(BaseModel):
    kind: str
    label: str
    count: int = Field(description="Properties with at least one finding of this kind")


class AssessorMeta(BaseModel):
    release: str
    before: AssessorYear
    after: AssessorYear
    attribution: str
    towns: list[AssessorTown]
    kinds: list[AssessorKind]


class AssessorSuggestion(BaseModel):
    id: str
    address: str
    village: str | None
    town: str
    lon: float
    lat: float
    match: Literal["exact", "close", "nearby"]


class AssessorSuggestions(BaseModel):
    items: list[AssessorSuggestion]


class AssessorReview(BaseModel):
    status: Literal["confirmed", "dismissed", "follow_up"]
    note: str
    by: str
    at: str = Field(description="ISO 8601 time of the last change")


class AssessorReviewPut(BaseModel):
    status: Literal["confirmed", "dismissed", "follow_up"] | None = Field(description="null clears the review")
    note: str = Field("", max_length=NOTE_MAX)


class AssessorFocus(BaseModel):
    x: float
    y: float
    w: float
    h: float


class AssessorCard(BaseModel):
    id: str
    address: str
    village: str | None
    town: str
    lon: float
    lat: float
    status: str = Field(description="changed | unsure | none | not_checked (clients accept unknown values)")
    summary: str
    confidence: float
    confidence_label: Literal["High", "Medium", "Low"]
    kinds: list[str]
    area_sqft: float | None
    before_url: str = Field(description="Empty when the property has no photo")
    after_url: str
    focus: AssessorFocus | None
    review: AssessorReview | None


class AssessorCoverage(BaseModel):
    """How much of the list's place has been checked: an empty list says nothing about unchecked properties."""

    checked: int = Field(description="Properties that were checked as a whole")
    spot_checked: int = Field(default=0, description="Only single spots were checked there, not whole properties")
    parcels: int


class AssessorList(BaseModel):
    total: int
    likely: int
    coverage: AssessorCoverage | None = Field(default=None, description="For the list's town or village, else all")
    items: list[AssessorCard]
    next_offset: int | None


class AssessorFilters(BaseModel):
    kinds: list[str]
    town_id: int | None
    village: str | None
    min_area: float | None
    max_area: float | None
    level: Literal["likely"] | None
    review: str | None
    sort: Literal["best", "size", "address"]


class AssessorSearch(AssessorList):
    query: AssessorFilters
    words: str = Field(description="The filters in words, e.g. 'Pools in Hyannis'")
    understood: bool
    source: Literal["claude", "rules", "none"] = Field(description="Who read the question")


class AssessorView(BaseModel):
    view: int
    label: str
    before_url: str
    after_url: str
    width_ft: float
    m_per_px: float
    outline: list[list[list[float]]] = Field(description="Parcel rings in picture fractions 0..1")


class AssessorFinding(BaseModel):
    id: str
    kind: str
    label: str
    level: Literal["likely", "possible"]
    summary: str
    confidence: float
    confidence_label: str
    area_sqft: float | None
    area_low: float | None
    area_high: float | None
    view: int
    shape: list[list[float]] | None
    record_check: Literal["maybe_recorded", "maybe_missing", "unknown"]
    record_text: str | None


class AssessorRecord(BaseModel):
    fy: int | None
    records: int
    use: str | None
    year_built: int | None
    bld_area: int | None
    res_area: int | None
    stories: float | None
    style: str | None
    units: int | None
    bldg_val: int | None
    land_val: int | None
    other_val: int | None
    total_val: int | None


class AssessorChecked(BaseModel):
    method: str
    whole: bool = Field(default=True, description="False: only single spots of the property were looked at")
    before: str
    after: str


class AssessorAiChange(BaseModel):
    kind: str
    label: str
    what: str
    sure: bool
    view: int
    certainty: int | None = Field(default=None, description="0 to 100, Claude's own number (not calibrated)")
    shape: list[list[float]] | None = Field(default=None, description="Outline in fractions of the picture `view`")
    area_sqft: float | None = Field(default=None, description="Size of the outline on the ground")


class AssessorAiCheck(BaseModel):
    """A live AI quick check of one property (POST .../ai-check): a single look at both photos, not the release's
    method, never written into the release."""

    verdict: Literal["change", "none", "unclear"]
    summary: str
    changes: list[AssessorAiChange]
    model: str
    at: str = Field(description="ISO 8601 time of the check, UTC")
    views: int = Field(description="How many photo pairs were looked at")


class AssessorProperty(AssessorCard):
    bbox: list[float]
    geometry: dict[str, Any] = Field(description="GeoJSON Polygon or MultiPolygon, WGS84")
    area_lot_sqft: float
    views: list[AssessorView]
    findings: list[AssessorFinding]
    record: AssessorRecord
    checked: AssessorChecked
    ai_check: AssessorAiCheck | None = Field(default=None, description="A live AI quick check, if one was asked for")


class AssessorAt(BaseModel):
    items: list[AssessorCard]


class AssessorPointGeometry(BaseModel):
    type: Literal["Point"] = "Point"
    coordinates: list[float]


class AssessorPointProps(BaseModel):
    id: str
    address: str
    status: str
    kinds: list[str]
    confidence: float
    area_sqft: float | None
    review: str | None


class AssessorPoint(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: AssessorPointGeometry
    properties: AssessorPointProps


class AssessorPoints(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[AssessorPoint]


# ---- helpers ---------------------------------------------------------------------------------------------------------


def _review(r: Review | None) -> AssessorReview | None:
    if r is None:
        return None
    return AssessorReview(status=r.status, note=r.note, by=r.by, at=r.at.isoformat().replace("+00:00", "Z"))


def _year_label(year: int) -> str:
    return f"Spring {year}"


def csv_cell(v: Any) -> str:
    """A cell that a spreadsheet will not run as a formula (OWASP CSV injection): risky first characters get a '."""
    s = "" if v is None else str(v)
    return "'" + s if s.startswith(_CSV_RISK) else s


def _parse_bbox(bbox: str | None) -> tuple[float, float, float, float] | None:
    if not bbox:
        return None
    try:
        w, s, e, n = (float(x) for x in bbox.split(","))
    except ValueError:
        raise ApiError(422, "validation_error", "bbox must be west,south,east,north in degrees.") from None
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ApiError(422, "validation_error", "bbox must be west,south,east,north with west < east, south < north.")
    return w, s, e, n


class Service:
    """The assessor endpoints' state: the release, the reviews and the readers of area questions."""

    def __init__(
        self,
        release: AssessorRelease,
        reviews: Callable[[], ReviewStore],
        claude: ClaudeAreaReader,
        checker: AiChecker | None = None,
    ) -> None:
        self.release, self.reviews, self.claude = release, reviews, claude
        self.checker = checker if checker is not None else AiChecker()
        self._reader: tuple[str, AreaReader] | None = None

    def store(self) -> ReleaseStore:
        rel = self.release
        if rel.state == "ready" and rel.store is not None:
            return rel.store
        if rel.state == "off":
            raise ApiError(503, "assessor_unavailable", "Assessor mode is not set up on this server.")
        msg = "The assessor data is loading. Try again in a minute."
        raise ApiError(503, "assessor_unavailable", msg, retry_after_s=30, details={"state": rel.state})

    def reader(self, st: ReleaseStore) -> AreaReader:
        if self._reader is None or self._reader[0] != st.release:
            towns = {tid: t["name"] for tid, t in st.towns.items()}
            aliases = {
                name: (int(a["town_id"]), a.get("village")) for name, a in (st.meta.get("place_aliases") or {}).items()
            }
            labels = {k["kind"]: k["label"] for k in st.kinds()}
            self._reader = (st.release, AreaReader(towns, dict(st.villages), labels, aliases))
        return self._reader[1]

    def vocab(self, st: ReleaseStore) -> Vocab:
        return Vocab(
            release=st.release,
            before=int(st.meta.get("before_year", BEFORE_YEAR)),
            after=int(st.meta.get("after_year", AFTER_YEAR)),
            towns={tid: t["name"] for tid, t in st.towns.items()},
            villages=dict(st.villages),
            kinds={k["kind"]: k["label"] for k in st.kinds()},
        )

    def photo_url(self, st: ReleaseStore, pid: str, view: int, which: str) -> str:
        return f"/api/v1{PREFIX}/photos/{pid}/{view}/{which}?r={st.release}"


def _card(
    svc: Service, st: ReleaseStore, row: Any, best: Any | None, views: set[int] | None, review: Review | None
) -> AssessorCard:
    """A card from a result+parcel row (or a bare parcel row: not checked)."""
    keys = row.keys()
    pid = row["parcel_id"] if "parcel_id" in keys else row["id"]
    status = row["status"] if "status" in keys else "not_checked"
    conf = float(row["confidence"]) if "confidence" in keys else 0.0
    view = best["view"] if best is not None else (min(views) if views else None)
    has_photo = view is not None and (views is None or view in views)
    shape = json.loads(best["shape"]) if best is not None and best["shape"] else None
    return AssessorCard(
        id=pid,
        address=row["address"] or "No address on record",
        village=row["village"],
        town=row["town"],
        lon=row["lon"],
        lat=row["lat"],
        status=status,
        summary=row["summary"] if "summary" in keys else "Not checked yet.",
        confidence=conf,
        confidence_label=confidence_label(conf),  # ty: ignore[invalid-argument-type]
        kinds=json.loads(row["kinds"]) if "kinds" in keys and row["kinds"] else [],
        area_sqft=row["area_sqft"] if "kinds" in keys else None,
        before_url=svc.photo_url(st, pid, view, "before") if has_photo and view is not None else "",
        after_url=svc.photo_url(st, pid, view, "after") if has_photo and view is not None else "",
        focus=AssessorFocus(**fb) if (fb := focus_box(shape)) else None,
        review=_review(review),
    )


def _match_summary(findings: Sequence[Any]) -> str:
    """The text of a card in a list of some kinds: up to two of the matching findings, the likely ones if there are
    any; possible ones say that they are not certain (the words of the property's own summary)."""
    likely = [x for x in findings if x["level"] == "likely"]
    if likely:
        more = f" And {len(likely) - 2} more." if len(likely) > 2 else ""
        return " ".join(x["summary"] for x in likely[:2]) + more
    text = findings[0]["summary"]
    return f"Possible change, not certain: {text[:1].lower()}{text[1:]}"


def _filters(
    kinds: str | None,
    town_id: int | None,
    village: str | None,
    min_area: float | None,
    max_area: float | None,
    level: str | None,
    sort: str,
    bbox: str | None,
) -> Filters:
    ks = [k.strip() for k in (kinds or "").split(",") if k.strip()]
    if any(not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", k) for k in ks):
        raise ApiError(422, "validation_error", "kinds must be a comma separated list of kinds.")
    if min_area is not None and max_area is not None and min_area > max_area:
        raise ApiError(422, "validation_error", "min_area must not be larger than max_area.")
    return Filters(
        kinds=ks,
        town_id=town_id,
        village=village or None,
        min_area=min_area,
        max_area=max_area,
        level="likely" if level == "likely" else None,
        sort=sort,  # ty: ignore[invalid-argument-type]
        bbox=_parse_bbox(bbox),
    )


def _apply_review(f: Filters, review: str | None, mine: dict[str, Review]) -> None:
    if review is None:
        return
    if review == "none":
        f.except_ids = set(mine)
    elif review == "reviewed":
        f.only_ids = set(mine)
    else:
        f.only_ids = {pid for pid, r in mine.items() if r.status == review}


async def _list(
    svc: Service, st: ReleaseStore, f: Filters, mine: dict[str, Review], limit: int, offset: int
) -> AssessorList:
    def work() -> AssessorList:
        total, likely, rows = st.changes(f, limit, offset)
        found = st.matching_findings([r["parcel_id"] for r in rows], f.kinds)
        items = []
        for r in rows:
            fs = found.get(r["parcel_id"], [])
            card = _card(svc, st, r, fs[0] if fs else None, None, mine.get(r["parcel_id"]))
            if f.kinds and fs:  # the card is about what was asked for
                card.summary = _match_summary(fs)
            items.append(card)
        nxt = offset + len(rows) if offset + len(rows) < total else None
        checked, spot, parcels = st.coverage(f)
        cover = AssessorCoverage(checked=checked, spot_checked=spot, parcels=parcels)
        return AssessorList(total=total, likely=likely, coverage=cover, items=items, next_offset=nxt)

    return await run_in_threadpool(work)


def install(
    v1: FastAPI,
    *,
    release: AssessorRelease,
    reviews: Callable[[], ReviewStore],
    claude: ClaudeAreaReader,
    checker: AiChecker | None = None,
) -> Service:
    """Mount the assessor endpoints on the /api/v1 app."""
    svc = Service(release, reviews, claude, checker)
    tags: list[str | Enum] = ["assessor"]

    def pid_ok(pid: str) -> str:
        if not _ID_RX.match(pid):
            raise ApiError(404, "not_found", "No such property.")
        return pid

    async def my_reviews(caller: Caller) -> dict[str, Review]:
        return await svc.reviews().for_user(caller.user_id)

    @v1.get(f"{PREFIX}/meta", operation_id="getAssessorMeta", tags=tags, responses=COMMON_ERR)
    async def meta(_: LoggedIn) -> AssessorMeta:
        st = svc.store()

        def work() -> AssessorMeta:
            towns = [
                AssessorTown(
                    id=t["id"],
                    name=t["name"],
                    fy=t["fy"],
                    parcels=t["parcels"],
                    checked=t["checked"],
                    spot_checked=t["spot_checked"],
                    changed=t["changed"],
                    unsure=t["unsure"],
                    bbox=[t["min_lon"], t["min_lat"], t["max_lon"], t["max_lat"]],
                    villages=st.villages.get(t["id"], []),
                )
                for t in st.towns.values()
            ]
            b, a = int(st.meta.get("before_year", BEFORE_YEAR)), int(st.meta.get("after_year", AFTER_YEAR))
            return AssessorMeta(
                release=st.release,
                before=AssessorYear(year=b, label=_year_label(b)),
                after=AssessorYear(year=a, label=_year_label(a)),
                attribution=str(st.meta.get("attribution", ATTRIBUTION)),
                towns=towns,
                kinds=[AssessorKind(**k) for k in st.kinds()],
            )

        return await run_in_threadpool(work)

    @v1.get(f"{PREFIX}/suggest", operation_id="suggestAssessorAddress", tags=tags, responses=COMMON_ERR)
    async def suggest(
        _: LoggedIn,
        q: Annotated[str, Query(max_length=200)] = "",
        limit: Annotated[int, Query(ge=1, le=20)] = 8,
    ) -> AssessorSuggestions:
        st = svc.store()
        if not q.strip():
            return AssessorSuggestions(items=[])
        got = await run_in_threadpool(st.suggest, q, limit)
        return AssessorSuggestions(
            items=[
                AssessorSuggestion(
                    id=s.id, address=s.address, village=s.village, town=s.town, lon=s.lon, lat=s.lat, match=s.match
                )
                for s in got
            ]
        )

    @v1.get(
        f"{PREFIX}/properties/{{parcel_id}}",
        operation_id="getAssessorProperty",
        tags=tags,
        responses={**COMMON_ERR, 404: ERR},
    )
    async def get_property(parcel_id: ParcelId, caller: LoggedIn) -> AssessorProperty:
        st = svc.store()
        pid = pid_ok(parcel_id)
        review = await svc.reviews().get(caller.user_id, pid)

        def work() -> AssessorProperty:
            p = st.parcel(pid)
            if p is None:
                raise ApiError(404, "not_found", "No such property.")
            res = st.result(pid)
            fs = st.findings(pid)
            photos = st.photos(pid)
            views = {ph["view"] for ph in photos}
            row = _merge(p, res)
            card = _card(svc, st, row, fs[0] if fs else None, views, review)
            findings = [
                AssessorFinding(
                    id=f["id"],
                    kind=f["kind"],
                    label=f["label"],
                    level=f["level"],
                    summary=f["summary"],
                    confidence=f["confidence"],
                    confidence_label=confidence_label(f["confidence"]),
                    area_sqft=f["area_sqft"],
                    area_low=f["area_low"],
                    area_high=f["area_high"],
                    view=f["view"],
                    shape=json.loads(f["shape"]) if f["shape"] else None,
                    record_check=f["record_check"],
                    record_text=f["record_text"],
                )
                for f in fs
            ]
            view_models = [
                AssessorView(
                    view=ph["view"],
                    label=ph["label"],
                    before_url=svc.photo_url(st, pid, ph["view"], "before"),
                    after_url=svc.photo_url(st, pid, ph["view"], "after"),
                    width_ft=round((ph["east"] - ph["west"]) * FT_PER_M, 1),
                    m_per_px=ph["m_per_px"],
                    outline=json.loads(ph["outline"]),
                )
                for ph in photos
            ]
            record = AssessorRecord(
                fy=p["fy"],
                records=p["records"],
                use=p["use_desc"] or p["use_code"],
                year_built=p["year_built"],
                bld_area=p["bld_area"],
                res_area=p["res_area"],
                stories=p["stories"],
                style=p["style"],
                units=p["units"],
                bldg_val=p["bldg_val"],
                land_val=p["land_val"],
                other_val=p["other_val"],
                total_val=p["total_val"],
            )
            b, a = int(st.meta.get("before_year", BEFORE_YEAR)), int(st.meta.get("after_year", AFTER_YEAR))
            method = (res["method"] if res is not None else "") or "not checked"
            return AssessorProperty(
                **card.model_dump(),
                bbox=[p["min_lon"], p["min_lat"], p["max_lon"], p["max_lat"]],
                geometry=json.loads(p["geometry"]),
                area_lot_sqft=p["area_sqft"],
                views=view_models,
                findings=findings,
                record=record,
                checked=AssessorChecked(
                    method=method, whole=method == st.method, before=_year_label(b), after=_year_label(a)
                ),
                ai_check=_ai(hit) if (hit := svc.checker.cached(st.release, pid)) is not None else None,
            )

        return await run_in_threadpool(work)

    @v1.get(f"{PREFIX}/at", operation_id="getAssessorAt", tags=tags, responses=COMMON_ERR)
    async def at(
        caller: LoggedIn,
        lon: Annotated[float, Query(ge=-180, le=180)],
        lat: Annotated[float, Query(ge=-90, le=90)],
    ) -> AssessorAt:
        st = svc.store()
        mine = await my_reviews(caller)

        def work() -> AssessorAt:
            items = []
            for p in st.at(lon, lat):
                res = st.result(p["id"])
                fs = st.findings(p["id"])
                views = {ph["view"] for ph in st.photos(p["id"])}
                items.append(_card(svc, st, _merge(p, res), fs[0] if fs else None, views, mine.get(p["id"])))
            return AssessorAt(items=items)

        return await run_in_threadpool(work)

    @v1.get(
        f"{PREFIX}/photos/{{parcel_id}}/{{view}}/{{which}}",
        operation_id="getAssessorPhoto",
        tags=tags,
        responses={**COMMON_ERR, 404: ERR, 200: {"content": {"image/jpeg": {}}, "description": "JPEG"}},
        response_class=Response,
    )
    async def photo(
        request: Request,
        parcel_id: ParcelId,
        view: Annotated[int, Path(ge=0, le=99)],
        which: Literal["before", "after"],
        _: LoggedIn,
        r: Annotated[str | None, Query(max_length=64, description="Release (cache key)")] = None,
    ) -> Response:
        st = svc.store()
        pid = pid_ok(parcel_id)
        row = await run_in_threadpool(st.photo, pid, view)
        if row is None:
            raise ApiError(404, "not_found", "No such photo.")
        pack, off, ln = row[f"{which}_pack"], row[f"{which}_off"], row[f"{which}_len"]
        etag = '"' + hashlib.sha256(f"{st.release}:{pack}:{off}:{ln}".encode()).hexdigest()[:32] + '"'
        current = r == st.release
        cache = "private, max-age=31536000, immutable" if current else "private, no-cache"
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
        try:
            data = await asyncio.to_thread(svc.release.photo, pack, off, ln)
        except ReleaseError as e:
            log.error("assessor photo unreadable", extra={"parcel_id": pid, "view": view, "error": str(e)})
            raise ApiError(404, "not_found", "This photo is not available.") from None
        except Exception as e:  # storage down: say so, the browser may try again
            log.error("assessor photo read failed", extra={"parcel_id": pid, "error": repr(e)})
            msg = "Photos are not readable right now."
            raise ApiError(503, "assessor_unavailable", msg, retry_after_s=10) from None
        return Response(data, media_type="image/jpeg", headers={"ETag": etag, "Cache-Control": cache})

    async def list_args(
        caller: Caller,
        kinds: str | None,
        town_id: int | None,
        village: str | None,
        min_area: float | None,
        max_area: float | None,
        level: str | None,
        review: str | None,
        sort: str,
        bbox: str | None,
    ) -> tuple[ReleaseStore, Filters, dict[str, Review]]:
        st = svc.store()
        f = _filters(kinds, town_id, village, min_area, max_area, level, sort, bbox)
        mine = await my_reviews(caller)
        _apply_review(f, review, mine)
        return st, f, mine

    Kinds = Annotated[str | None, Query(max_length=400, description="Comma separated kinds", examples=["pool,deck"])]
    TownId = Annotated[int | None, Query(ge=0)]
    Village = Annotated[str | None, Query(max_length=80)]
    Area = Annotated[float | None, Query(ge=0)]
    Level = Annotated[Literal["likely"] | None, Query()]
    ReviewQ = Annotated[Literal["confirmed", "dismissed", "follow_up", "none", "reviewed"] | None, Query()]
    SortQ = Annotated[Literal["best", "size", "address"], Query()]
    Bbox = Annotated[
        str | None, Query(max_length=100, description="west,south,east,north", examples=["-70.4,41.6,-70.2,41.7"])
    ]

    @v1.get(f"{PREFIX}/changes", operation_id="listAssessorChanges", tags=tags, responses={**COMMON_ERR, 422: ERR})
    async def changes(
        caller: LoggedIn,
        kinds: Kinds = None,
        town_id: TownId = None,
        village: Village = None,
        min_area: Area = None,
        max_area: Area = None,
        level: Level = None,
        review: ReviewQ = None,
        sort: SortQ = "best",
        bbox: Bbox = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ) -> AssessorList:
        st, f, mine = await list_args(caller, kinds, town_id, village, min_area, max_area, level, review, sort, bbox)
        return await _list(svc, st, f, mine, limit, offset)

    @v1.get(
        f"{PREFIX}/changes.geojson",
        operation_id="getAssessorChangePoints",
        tags=tags,
        responses={**COMMON_ERR, 422: ERR},
    )
    async def change_points(
        caller: LoggedIn,
        kinds: Kinds = None,
        town_id: TownId = None,
        village: Village = None,
        min_area: Area = None,
        max_area: Area = None,
        level: Level = None,
        review: ReviewQ = None,
        sort: SortQ = "best",
        bbox: Bbox = None,
    ) -> AssessorPoints:
        st, f, mine = await list_args(caller, kinds, town_id, village, min_area, max_area, level, review, sort, bbox)

        def work() -> AssessorPoints:
            feats = [
                AssessorPoint(
                    geometry=AssessorPointGeometry(coordinates=[r["lon"], r["lat"]]),
                    properties=AssessorPointProps(
                        id=r["parcel_id"],
                        address=r["address"],
                        status=r["status"],
                        kinds=json.loads(r["kinds"] or "[]"),
                        confidence=r["confidence"],
                        area_sqft=r["area_sqft"],
                        review=mine[r["parcel_id"]].status if r["parcel_id"] in mine else None,
                    ),
                )
                for r in st.iter_changes(f, 2000)
            ]
            return AssessorPoints(features=feats)

        return await run_in_threadpool(work)

    @v1.get(
        f"{PREFIX}/changes.csv",
        operation_id="getAssessorChangesCsv",
        tags=tags,
        response_class=StreamingResponse,
        responses={**COMMON_ERR, 422: ERR, 200: {"content": {"text/csv": {}}, "description": "CSV file"}},
    )
    async def changes_csv(
        caller: LoggedIn,
        kinds: Kinds = None,
        town_id: TownId = None,
        village: Village = None,
        min_area: Area = None,
        max_area: Area = None,
        level: Level = None,
        review: ReviewQ = None,
        sort: SortQ = "best",
        bbox: Bbox = None,
    ) -> StreamingResponse:
        st, f, mine = await list_args(caller, kinds, town_id, village, min_area, max_area, level, review, sort, bbox)
        return StreamingResponse(
            csv_rows(st, f, mine),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="earthgrep-changes-{st.release}.csv"',
                "Cache-Control": "private, no-store",
            },
        )

    @v1.get(f"{PREFIX}/search", operation_id="searchAssessorChanges", tags=tags, responses={**COMMON_ERR, 422: ERR})
    async def search(
        caller: LoggedIn,
        q: Annotated[str, Query(max_length=300, description="An area question in words")] = "",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ) -> AssessorSearch:
        st = svc.store()
        rules = svc.reader(st)
        text = " ".join(q.split())
        af, understood = AreaFilters(), False
        source: Literal["claude", "rules", "none"] = "none"
        if text:
            got = await svc.claude.read(text, svc.vocab(st), caller.user_id) if svc.claude.enabled else None
            rf, r_understood = rules.read(text)
            if got is not None and got[1]:
                af, understood, source = got[0], True, "claude"
            elif r_understood:
                af, understood, source = rf, True, "rules"
        f = Filters(
            kinds=af.kinds,
            town_id=af.town_id,
            village=af.village,
            min_area=af.min_area,
            max_area=af.max_area,
            level=af.level,
            sort=af.sort,
        )
        mine = await my_reviews(caller)
        _apply_review(f, af.review if af.review in REVIEWS else None, mine)
        lst = await _list(svc, st, f, mine, limit, offset)
        return AssessorSearch(
            **lst.model_dump(),
            query=AssessorFilters(
                kinds=af.kinds,
                town_id=af.town_id,
                village=af.village,
                min_area=af.min_area,
                max_area=af.max_area,
                level=af.level,
                review=af.review,
                sort=af.sort,
            ),
            words=rules.words(af) if understood else "All changes",
            understood=understood,
            source=source,
        )

    @v1.post(
        f"{PREFIX}/properties/{{parcel_id}}/ai-check",
        operation_id="postAssessorAiCheck",
        tags=tags,
        responses={**COMMON_ERR, 404: ERR, 429: ERR, 502: ERR, 504: ERR},
    )
    async def ai_check(parcel_id: ParcelId, caller: LoggedIn, x_earthgrep_client: ClientHeader) -> AssessorAiCheck:
        """A live AI quick check of this property's photos (assessor_check.py). Cached per release and property."""
        st = svc.store()
        pid = pid_ok(parcel_id)
        hit = svc.checker.cached(st.release, pid)
        if hit is not None:
            return _ai(hit)
        if await run_in_threadpool(st.parcel, pid) is None:
            raise ApiError(404, "not_found", "No such property.")
        photos = await run_in_threadpool(st.photos, pid)

        def read_pairs() -> list[ViewPair]:
            pairs = []
            for ph in photos[: svc.checker.max_views]:
                before = svc.release.photo(ph["before_pack"], ph["before_off"], ph["before_len"])
                after = svc.release.photo(ph["after_pack"], ph["after_off"], ph["after_len"])
                ground = ((ph["east"] - ph["west"]) * FT_PER_M, (ph["north"] - ph["south"]) * FT_PER_M)
                pairs.append(ViewPair(int(ph["view"]), before, after, json.loads(ph["outline"]), ground))
            return pairs

        try:
            pairs = await asyncio.to_thread(read_pairs)
        except Exception as e:
            log.error("assessor ai-check: photos unreadable", extra={"parcel_id": pid, "error": repr(e)})
            msg = "Photos are not readable right now."
            raise ApiError(503, "assessor_unavailable", msg, retry_after_s=10) from None
        b, a = int(st.meta.get("before_year", BEFORE_YEAR)), int(st.meta.get("after_year", AFTER_YEAR))
        try:
            result = await svc.checker.check(st.release, pid, pairs, b, a, caller.user_id)
        except CheckError as e:
            raise ApiError(e.status, e.code, e.message, retry_after_s=e.retry_after_s) from None
        return _ai(result)

    @v1.put(
        f"{PREFIX}/properties/{{parcel_id}}/review",
        operation_id="putAssessorReview",
        tags=tags,
        responses={**COMMON_ERR, 404: ERR, 422: ERR},
    )
    async def put_review(
        parcel_id: ParcelId, body: AssessorReviewPut, caller: LoggedIn, x_earthgrep_client: ClientHeader
    ) -> AssessorReview | None:
        st = svc.store()
        pid = pid_ok(parcel_id)
        if await run_in_threadpool(st.parcel, pid) is None:
            raise ApiError(404, "not_found", "No such property.")
        status: ReviewStatus | None = body.status
        by = caller.user.name or caller.user.email
        r = await svc.reviews().put(caller.user_id, by, pid, status, body.note.strip())
        return _review(r)

    return svc


def _ai(r: CheckResult) -> AssessorAiCheck:
    return AssessorAiCheck(
        verdict=r.verdict,
        summary=r.summary,
        changes=[
            AssessorAiChange(
                kind=c.kind,
                label=KIND_LABELS.get(c.kind, c.kind),
                what=c.what,
                sure=c.sure,
                view=c.view,
                certainty=c.certainty,
                shape=c.shape,
                area_sqft=c.area_sqft,
            )
            for c in r.changes
        ],
        model=r.model,
        at=r.at,
        views=r.views,
    )


def _merge(parcel: Any, result: Any | None) -> dict[str, Any] | Any:
    """A parcel row with its result's fields (or the parcel alone: not checked)."""
    if result is None:
        return parcel
    d = {k: parcel[k] for k in parcel.keys()}  # noqa: SIM118 (sqlite3.Row)
    d.update({k: result[k] for k in result.keys()})  # noqa: SIM118
    return _Row(d)


class _Row(dict):
    """A dict that answers .keys() and [] like sqlite3.Row."""


def csv_rows(st: ReleaseStore, f: Filters, mine: dict[str, Review]) -> Iterator[str]:
    """The CSV file, a few hundred rows at a time (Starlette runs a sync iterator in its thread pool)."""
    head = [
        "id",
        "address",
        "village",
        "town",
        "status",
        "confidence",
        "confidence_label",
        "kinds",
        "area_sqft",
        "summary",
        "findings",
        "record_fy",
        "use",
        "year_built",
        "bld_area",
        "bldg_val",
        "land_val",
        "other_val",
        "total_val",
        "review",
        "review_note",
        "review_at",
        "lon",
        "lat",
    ]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    batch: list[Any] = []

    def flush() -> Iterator[str]:
        for r in batch:
            p = st.parcel(r["parcel_id"])
            fs = st.findings(r["parcel_id"])
            rv = mine.get(r["parcel_id"])
            findings = "; ".join(f"{KIND_LABELS.get(x['kind'], x['label'])} ({x['level']}): {x['summary']}" for x in fs)
            row = [
                r["parcel_id"],
                r["address"],
                r["village"],
                r["town"],
                r["status"],
                r["confidence"],
                confidence_label(r["confidence"]),
                " ".join(json.loads(r["kinds"] or "[]")),
                r["area_sqft"],
                r["summary"],
                findings,
                p["fy"] if p else None,
                (p["use_desc"] or p["use_code"]) if p else None,
                p["year_built"] if p else None,
                p["bld_area"] if p else None,
                p["bldg_val"] if p else None,
                p["land_val"] if p else None,
                p["other_val"] if p else None,
                p["total_val"] if p else None,
                rv.status if rv else "",
                rv.note if rv else "",
                rv.at.isoformat() if rv else "",
                r["lon"],
                r["lat"],
            ]
            w.writerow([csv_cell(x) for x in row])
        batch.clear()
        out = buf.getvalue()
        buf.seek(0)
        buf.truncate()
        yield out

    yield buf.getvalue()
    buf.seek(0)
    buf.truncate()
    for r in st.iter_changes(f, 500):
        batch.append(r)
        if len(batch) >= 200:
            yield from flush()
    if batch:
        yield from flush()
