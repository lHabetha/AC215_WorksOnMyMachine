"""Running a check for a tool (find_examples, check): places -> Checker -> labels in the store and check_result
events as Haiku answers. One place = one CheckItem; the label belongs to this search only (no label sharing).

Lenient examples (settings.check_lenient_examples, on by default; Linus, 30 Oct): an example that a source vouches
for (OSM, Wikidata, a geocoded web place) and that Haiku calls unsure on a coarse image (>= COARSE_IMAGE_M per pixel,
Sentinel-2) is labelled likely_yes (+0.5) instead, so it is accepted and seeds the search and LR. Haiku's own label
stays in raw_label, the reason in cap_reason. On sharp images, and for search results, Haiku's unsure stands.
The same for a trusted example whose image is censored (E1, 10 Nov: Haiku's reason says censored, pixelated,
blurred or mosaic): the source vouches for the place, the censoring is why it cannot see it, so no second look."""

import re
from collections import Counter
from datetime import UTC, datetime
from typing import NamedTuple
from uuid import UUID

from earthgrep.agent_schemas import (
    YEAR,
    CheckBias,
    CheckLabel,
    CheckResultData,
    ConceptCard,
    Direction,
    EventType,
    Label,
    LabelSource,
    LlmPurpose,
    Place,
    PlaceOrigin,
    Round,
    Search,
    new_id,
)
from earthgrep.chats import latest_labels
from earthgrep_agents.v2.api import CheckItem, CheckRequest, CheckVerdict, ToolContext

COARSE_IMAGE_M = 5.0  # images this coarse (Sentinel-2 10 m) cannot show small things: say so to the agent
SOURCE_LABELS = {"naip": "NAIP aerial photos", "sentinel2": "Sentinel-2 satellite images", "cbers4a": "CBERS-4A"}


def coarse_note(verdicts: list[CheckVerdict]) -> str | None:
    """A warning for the agent (and so the user) when some checked images were coarse: which source, how sharp."""
    seen = [v for v in verdicts if v.image_gsd_m is not None]
    coarse = [v for v in seen if (v.image_gsd_m or 0) >= COARSE_IMAGE_M]
    if not coarse:
        return None
    src = Counter(v.image_source or "?" for v in coarse).most_common(1)[0][0]
    gsd = max(v.image_gsd_m or 0 for v in coarse)
    return (
        f"{len(coarse)} of {len(seen)} images were {SOURCE_LABELS.get(src, src)} at {gsd:g} m per pixel: no sharper "
        "image came for those places (none covers them, e.g. NAIP skips restricted federal land, or a sharper source "
        "failed), so small features cannot be seen there; look at one yourself if a label matters, and tell the user"
    )


LENIENT_REASON = "lenient: trusted source on coarse imagery"
LENIENT_CENSORED = "lenient: trusted source, censored imagery"
TRUSTED_SOURCES = ("osm", "wikidata", "places")
CENSORED = re.compile(r"censor|pixelat|blurr|mosaic", re.I)  # Haiku's reason on a censored chip (check_system.md)


def lenient(v: CheckVerdict, place: Place) -> CheckVerdict:
    """unsure -> likely_yes for an example from a trusted source on a coarse image (see the module doc). Only when
    Haiku itself said unsure: a "no" that the sharpness cap turned into unsure stays unsure."""
    if not (
        place.origin is PlaceOrigin.example
        and str(place.source) in TRUSTED_SOURCES
        and v.label is CheckLabel.unsure
        and v.raw_label is CheckLabel.unsure
    ):
        return v
    if (v.image_gsd_m or 0) >= COARSE_IMAGE_M:
        why = LENIENT_REASON
    elif v.reason and CENSORED.search(v.reason):
        why = LENIENT_CENSORED
    else:
        return v
    v.label = CheckLabel.likely_yes
    v.cap_reason = f"{v.cap_reason}; {why}" if v.cap_reason else why
    return v


class CheckTime(NamedTuple):
    """The time a check looks at (CheckRequest's year, year_from, direction)."""

    year: int | None = None
    year_from: int | None = None
    direction: Direction | None = None


def check_time(search: Search, rnd: Round | None = None, example: bool = False) -> CheckTime:
    """The time a check looks at. A change round's results: the before/after pair. An example: the year its thing
    must be seen in (a change: the later year when gained, the earlier one when lost, as change_scan's anchor).
    Otherwise the round's or the search's year. The newest year (YEAR) stays year None: the newest image, as before
    older years existed."""
    if rnd is not None and rnd.change is not None and rnd.year_from is not None:
        if not example:
            return CheckTime(rnd.year, rnd.year_from, rnd.change.direction)
        year = rnd.year_from if rnd.change.direction == "lost" else rnd.year
    elif rnd is not None:
        year = rnd.year
    elif search.time_kind == "change" and search.direction == "lost" and search.year_from is not None:
        year = search.year_from
    else:
        year = search.year
    return CheckTime(None if year == YEAR else year)


def label_time(lab: Label) -> CheckTime:
    """The time a label was checked in, as check_time gives it (the newest year: year None)."""
    return CheckTime(None if lab.year == YEAR else lab.year, lab.year_from, lab.direction)


def labels_at(labels: list[Label], when: dict[UUID, CheckTime]) -> dict[UUID, Label]:
    """The label that counts per place (latest_labels) among the labels checked in that place's time: a place
    checked on 2025 photos has no label in a 2019 or a change round, and is checked again there. Places not in
    `when` keep their latest label of any time."""
    mine = [lab for lab in labels if lab.place_id not in when or same_time(label_time(lab), when[lab.place_id])]
    return latest_labels(mine)


def same_time(a: CheckTime, b: CheckTime) -> bool:
    """The newest year may be None (single year) or YEAR (a change pair's after year): the same time."""
    return (a.year or YEAR, a.year_from, a.direction) == (b.year or YEAR, b.year_from, b.direction)


def chip_url(chip_id: str | None) -> str | None:
    return f"/api/v1/chips/{chip_id}" if chip_id else None


async def check_places(
    ctx: ToolContext,
    search_id: UUID,
    card: ConceptCard,
    places: list[Place],
    *,
    bias: CheckBias = CheckBias.none,
    exclude: list[str] | None = None,
    round_id: UUID | None = None,
    year: int | None = None,
    year_from: int | None = None,
    direction: Direction | None = None,
) -> dict[UUID, CheckVerdict]:
    """Checks the places, streams a check_result event per answer and stores one Label per answered place (a place
    without an answer keeps no new label: it shows as unchecked). Returns the verdicts by place id. year, year_from,
    direction: the time checked (check_time; CheckRequest)."""
    if not places:
        return {}
    by_id = {p.id: p for p in places}
    req = CheckRequest(
        card=card,
        items=[CheckItem(place_id=p.id, lon=p.lon, lat=p.lat, geometry=p.geometry) for p in places],
        bias=bias,
        exclude=exclude or [],
        year=year,
        year_from=year_from,
        direction=direction,
    )

    relax = ctx.settings.check_lenient_examples

    async def on_verdict(v: CheckVerdict) -> None:
        if relax:
            lenient(v, by_id[v.place_id])
        if v.label is None:
            return
        await ctx.events.emit(
            EventType.check_result,
            CheckResultData(
                search_id=search_id,
                place_id=v.place_id,
                round_id=round_id,
                label=v.label,
                score=v.label.score,
                reason=v.reason,
                chip_id=v.chip_id,
                chip_url=chip_url(v.chip_id),
                seen=v.seen,
                capped=v.cap_reason is not None,
                image_source=v.image_source,
                image_gsd_m=v.image_gsd_m,
                captured=v.captured,
                before_chip_id=v.before_chip_id,
                before_chip_url=chip_url(v.before_chip_id),
                before_captured=v.before_captured,
            ),
        )

    call = ctx.call(LlmPurpose.check)
    verdicts = await ctx.checker.check(call, req, on_verdict)
    if relax:  # also for a checker that returns copies of what it streamed
        verdicts = [lenient(v, by_id[v.place_id]) for v in verdicts]
    now = datetime.now(UTC)
    labels = [
        Label(
            id=new_id(),
            search_id=search_id,
            place_id=v.place_id,
            label=v.label,
            score=v.label.score,
            raw_label=v.raw_label,
            cap_reason=v.cap_reason,
            source=LabelSource.haiku,
            reason=v.reason,
            instead=v.instead,
            seen=v.seen,
            bias=bias,
            prompt_version=req.prompt_version,
            chip_id=v.chip_id,
            before_chip_id=v.before_chip_id,
            round_id=round_id,
            message_id=ctx.message_id,
            lon=by_id[v.place_id].lon,
            lat=by_id[v.place_id].lat,
            year=year or YEAR,
            year_from=year_from,
            direction=direction,
            created_at=now,
        )
        for v in verdicts
        if v.label is not None
    ]
    if labels:
        await ctx.store.add_labels(labels)
    return {v.place_id: v for v in verdicts}
