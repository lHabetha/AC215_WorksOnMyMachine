"""Result quality of one agent message against frozen OSM truth: precision of the shown places, recall of the held-out
truth (D35). Pure functions over the job's events; scripts/bench.py calls them, scripts/bench_queries.py holds the
queries and their truth specs, scripts/truth/ the truth files (built by truth_osm.py on the lab VM).

- Shown places: the place ids of the LAST `show` event, resolved to lon/lat through the job's `round` events (the
  chat detail's places as a fallback), without the examples the show added (`example: True`, or any id seen in an
  `examples` event).
- Truth: a gzipped GeoJSON FeatureCollection per query; feature id "W123" / "R123" / "N123", geometry an outline
  (<= 50 vertices) or a Point, properties lon, lat, area_m2, small (below the spec's min_area_m2), name.
- A shown place hits a feature when its centre lies in the outline or within match_m of it (edge distance; metres
  to a Point), in the flat-earth frame of earthgrep_agents.geometry.
- precision = shown places that hit ANY truth feature / shown places (a result on an example's own object is a real
  find). None when nothing was shown.
- recall = distinct held-out, non-small features hit / held-out non-small features. Held-out = truth minus the
  examples' OSM objects (by id) minus features within exclude_m of an example centre (Wikidata and web examples have
  no OSM id). None when the held-out set is empty.
- precision_yes: the same over the shown places Haiku labelled sure_yes or likely_yes (check_result events, else a
  round item's check_score >= 0.5).
"""

import gzip
import hashlib
import json
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from earthgrep_agents.geometry import in_geometry, metres

YES_LABELS = frozenset({"sure_yes", "likely_yes"})
OSM_PREFIX = {"node": "N", "way": "W", "relation": "R"}


@dataclass(frozen=True)
class TruthSpec:
    region: str  # a region id ("US-MA", "FR-GES") or a country ("FR"), as osm.resolve_area takes it
    tags: tuple[str, ...]  # osm_find tag filters, ORed; conditions inside one filter are ANDed with ","
    min_area_m2: float = 0.0  # features below are `small`: they count for precision, not for recall
    match_m: float = 150.0  # a shown place within this distance of a feature hits it


@dataclass
class Quality:
    shown: int = 0
    hits: int = 0
    precision: float | None = None
    recall: float | None = None
    yes_shown: int = 0
    yes_hits: int = 0
    precision_yes: float | None = None
    held_out: int = 0  # held-out features that count for recall (non-small)
    recall_ceiling: float | None = None  # shown / held_out, capped at 1: the most recall k allowed (E4, 10 Nov)
    examples: int = 0
    examples_accepted: int = 0
    rounds: int = 0
    unresolved: int = 0  # shown ids with no coordinates in the events or the chat detail
    unmatched: list[dict[str, Any]] = field(default_factory=list)  # shown places that hit nothing, for spot checks

    def row(self) -> dict[str, Any]:
        return asdict(self)


def osm_key(ref: str | None) -> str | None:
    """'way/123' -> 'W123', 'relation/9' -> 'R9', 'node/4' -> 'N4'; None for Wikidata ids, URLs, result refs."""
    if not ref or "/" not in ref:
        return None
    kind, _, num = ref.partition("/")
    return f"{OSM_PREFIX[kind]}{int(num)}" if kind in OSM_PREFIX and num.isdigit() else None


def load_truth(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return list(json.load(f)["features"])


def write_truth(path: Path, features: list[dict[str, Any]]) -> str:
    """Writes a gzipped FeatureCollection (stable key order, mtime 0 so the bytes depend on the content only);
    returns its sha256."""
    body = json.dumps({"type": "FeatureCollection", "features": features}, sort_keys=True, separators=(",", ":"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as f:
        f.write(body.encode("utf-8"))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def truth_version(manifest: Path) -> str:
    return hashlib.sha256(manifest.read_bytes()).hexdigest()[:10]


def _segment_m(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def dist_m(lon: float, lat: float, geom: Mapping[str, Any]) -> float:
    """Metres from a point to a GeoJSON geometry: 0 inside a polygon, else the distance to the nearest ring edge
    (or to the Point). Flat earth around the point, like geometry.metres."""
    kind = geom.get("type")
    if kind == "Point":
        x, y = geom["coordinates"][:2]
        return metres(lon, lat, x, y)
    if in_geometry(lon, lat, dict(geom)):
        return 0.0
    polys = [geom.get("coordinates") or []] if kind == "Polygon" else geom.get("coordinates") or []
    kx, ky = 111_320 * math.cos(math.radians(lat)), 110_540
    best = math.inf
    for rings in polys:
        for ring in rings:
            pts = [((x - lon) * kx, (y - lat) * ky) for x, y in ring]
            for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1], strict=True):
                best = min(best, _segment_m(0.0, 0.0, ax, ay, bx, by))
    return best


def _hits(lon: float, lat: float, features: Iterable[Mapping[str, Any]], match_m: float) -> set[str]:
    return {str(f["id"]) for f in features if dist_m(lon, lat, f["geometry"]) <= match_m}


def shown_places(
    events: Sequence[Mapping[str, Any]], detail_places: Sequence[Mapping[str, Any]] = ()
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """(shown places with lon/lat/label, the search's examples, unresolved shown ids) from a job's events.

    The last `show` event decides what is shown; coordinates come from every `round` event (later ones win, they
    carry check_score) and then from the chat detail's places. Examples never count as shown."""
    by_id: dict[str, dict[str, Any]] = {}
    examples: dict[str, dict[str, Any]] = {}
    labels: dict[str, str] = {}
    last_show: Mapping[str, Any] | None = None
    for e in events:
        d = e.get("data") or {}
        t = e.get("type")
        if t == "round":
            for item in d.get("results") or []:
                pid = str(item["place_id"])
                if item.get("example"):
                    examples.setdefault(
                        pid, {"id": pid, "ref": item.get("ref"), "lon": item["lon"], "lat": item["lat"]}
                    )
                by_id[pid] = dict(item)
        elif t == "examples":
            for p in d.get("examples") or []:
                examples[str(p["id"])] = dict(p)
        elif t == "check_result":
            labels[str(d["place_id"])] = str(d.get("label"))
        elif t == "show":
            last_show = d
    for p in detail_places:
        pid = str(p.get("id"))
        if p.get("origin") == "example":
            examples.setdefault(pid, dict(p))
        else:
            by_id.setdefault(pid, dict(p))
    shown: list[dict[str, Any]] = []
    unresolved = 0
    for pid in [str(i) for i in (last_show or {}).get("place_ids") or []]:
        if pid in examples:
            continue
        item = by_id.get(pid)
        if item is None or item.get("lon") is None:
            unresolved += 1
            continue
        shown.append(item | {"place_id": pid, "label": labels.get(pid)})
    return shown, list(examples.values()), unresolved


def held_out(
    truth: Sequence[Mapping[str, Any]], examples: Sequence[Mapping[str, Any]], exclude_m: float = 200.0
) -> list[dict[str, Any]]:
    """Truth minus the examples: by OSM id, and anything within exclude_m of an example centre."""
    keys = {k for k in (osm_key(ex.get("ref")) for ex in examples) if k}
    out = []
    for f in truth:
        if str(f["id"]) in keys:
            continue
        if any(
            dist_m(ex["lon"], ex["lat"], f["geometry"]) <= exclude_m for ex in examples if ex.get("lon") is not None
        ):
            continue
        out.append(dict(f))
    return out


def score(
    events: Sequence[Mapping[str, Any]],
    truth: Sequence[Mapping[str, Any]],
    spec: TruthSpec,
    detail_places: Sequence[Mapping[str, Any]] = (),
) -> Quality:
    shown, examples, unresolved = shown_places(events, detail_places)
    held = held_out(truth, examples)
    counted = {str(f["id"]) for f in held if not (f.get("properties") or {}).get("small")}
    q = Quality(
        shown=len(shown),
        examples=len(examples),
        examples_accepted=sum(bool(ex.get("accepted")) for ex in examples),
        rounds=len({str(e["data"]["round_id"]) for e in events if e.get("type") == "round" and e.get("data")}),
        unresolved=unresolved,
    )
    found: set[str] = set()
    for p in shown:
        hit = _hits(p["lon"], p["lat"], truth, spec.match_m)
        yes = _yes(p)
        q.yes_shown += yes
        if hit:
            q.hits += 1
            q.yes_hits += yes
            found |= hit & counted
        else:
            q.unmatched.append({k: p.get(k) for k in ("place_id", "lon", "lat", "chip_id", "label")})
    q.held_out = len(counted)
    q.precision = q.hits / q.shown if q.shown else None
    q.precision_yes = q.yes_hits / q.yes_shown if q.yes_shown else None
    q.recall = len(found) / len(counted) if counted else None
    q.recall_ceiling = min(1.0, q.shown / len(counted)) if counted else None
    return q


def _yes(place: Mapping[str, Any]) -> bool:
    """Haiku said yes: the check_result label, else the round item's check_score (>= 0.5 is likely_yes or better)."""
    if place.get("label") is not None:
        return place["label"] in YES_LABELS
    return place.get("check_score") is not None and float(place["check_score"]) >= 0.5


def _stats(values: list[float]) -> dict[str, float] | None:
    return {"mean": statistics.fmean(values), "min": min(values), "max": max(values)} if values else None


def aggregate(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Per query (rows sharing a name): mean / min / max over the repeats of precision, recall and precision_yes;
    macro: the mean over the queries that have a value."""
    queries: dict[str, dict[str, Any]] = {}
    for name in dict.fromkeys(str(r["name"]) for r in rows if "precision" in r):
        mine = [r for r in rows if r["name"] == name]
        queries[name] = {
            m: _stats([float(r[m]) for r in mine if r.get(m) is not None])
            for m in ("precision", "recall", "precision_yes", "recall_ceiling")
        } | {"repeats": len(mine), "shown": statistics.fmean(int(r.get("shown") or 0) for r in mine)}
    out: dict[str, Any] = {"queries": queries, "n_queries": len(queries)}
    for m in ("precision", "recall", "precision_yes", "recall_ceiling"):
        means = [q[m]["mean"] for q in queries.values() if q[m]]
        out[f"macro_{m}"] = statistics.fmean(means) if means else None
    return out
