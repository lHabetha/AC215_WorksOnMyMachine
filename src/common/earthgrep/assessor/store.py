"""Read-only access to one assessor release (`assessor.sqlite`, docs/assessor/CONTRACT.md).

The file is opened read-only and immutable, one connection per thread (sqlite3 connections must not be shared between
threads; the file never changes, so every thread sees the same data). The street index for `suggest` is built once
in memory (about 20,000 street names): exact, prefix and one-typo lookups (a SymSpell deletion index) find candidate
streets in well under a millisecond, then SQLite's (street_key, number) index finds the numbers.

Ranking rules (contract): a place in the query ranks and never hides; a number that does not exist on the street
gives the nearest numbers on that street, marked `nearby`; the list is never empty when a street is close."""

import json
import math
import sqlite3
import threading
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal

from earthgrep.assessor.address import (
    DIRECTIONS,
    EXPAND,
    SUFFIXES,
    TYPE_WORDS,
    Query,
    deletes,
    edit_distance,
    loose,
    norm_unit,
    parse_query,
    place_key,
)
from earthgrep.assessor.schema import KIND_LABELS

Match = Literal["exact", "close", "nearby"]
Sort = Literal["best", "size", "address"]
_DIRS = frozenset(DIRECTIONS.values())
_LONG_TYPES: dict[str, str] = {k: v for k, v in SUFFIXES.items() if v in TYPE_WORDS}


@dataclass(frozen=True)
class Suggestion:
    id: str
    address: str
    village: str | None
    town: str
    lon: float
    lat: float
    match: Match
    cost: float = 0.0


@dataclass
class Filters:
    """The filters of GET /changes (contract `Filters`), plus id sets from the review store."""

    kinds: list[str] = field(default_factory=list)
    town_id: int | None = None
    village: str | None = None
    min_area: float | None = None
    max_area: float | None = None
    level: Literal["likely"] | None = None
    sort: Sort = "best"
    bbox: tuple[float, float, float, float] | None = None
    only_ids: set[str] | None = None  # review filter: only these parcels
    except_ids: set[str] | None = None  # review filter "none": not these


@dataclass(frozen=True)
class _Street:
    key: str
    town_id: int
    tokens: tuple[str, ...]
    name: str  # loose name tokens glued together (no types, no directions)
    types: frozenset[str]
    dirs: frozenset[str]
    full: str  # every word but the types, abbreviations written out ("W CAPT BAKER RD" -> "WESTCAPTAINBAKER")


def _parts(tokens: Sequence[str]) -> tuple[str, frozenset[str], frozenset[str], str]:
    name = [t for t in tokens if t not in TYPE_WORDS and t not in _DIRS]
    if not name:  # "E ST", "N RD": the direction is the name
        name = [t for t in tokens if t not in TYPE_WORDS] or list(tokens)
        dirs: frozenset[str] = frozenset()
    else:
        dirs = frozenset(t for t in tokens if t in _DIRS)
    full = "".join(loose(EXPAND.get(t, t)) for t in tokens if t not in TYPE_WORDS) or "".join(tokens)
    return "".join(loose(t) for t in name), frozenset(t for t in tokens if t in TYPE_WORDS), dirs, full


def _limit(n: int) -> int:
    """Typos allowed between street names, n = the longer name's letters."""
    return 0 if n <= 2 else 1 if n <= 6 else 2 if n <= 12 else 3


def _pip(x: float, y: float, rings: list[list[list[float]]]) -> bool:
    """Even-odd point in polygon over all rings (holes included)."""
    inside = False
    for ring in rings:
        n = len(ring)
        j = n - 1
        for i in range(n):
            xi, yi = ring[i][0], ring[i][1]
            xj, yj = ring[j][0], ring[j][1]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-300) + xi:
                inside = not inside
            j = i
    return inside


def contains(geometry: dict[str, Any], lon: float, lat: float) -> bool:
    """True if the GeoJSON Polygon or MultiPolygon contains the point."""
    if geometry.get("type") == "Polygon":
        return _pip(lon, lat, geometry["coordinates"])
    if geometry.get("type") == "MultiPolygon":
        return any(_pip(lon, lat, poly) for poly in geometry["coordinates"])
    return False


class ReleaseStore:
    """One release, read only. Safe to share between threads."""

    _CHECKED = (
        "coalesce(sum(r.status != 'not_checked' AND r.method = ?), 0), "
        "coalesce(sum(r.status != 'not_checked' AND r.method != ?), 0)"
    )  # (properties checked as a whole, properties where only single spots were checked)

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(self.path)
        self._local = threading.local()
        self._coverage: dict[tuple[int | None, str | None], tuple[int, int, int]] = {}  # the release never changes
        con = self._conn()
        self.meta: dict[str, Any] = {k: json.loads(v) for k, v in con.execute("SELECT key, value FROM meta")}
        self.release: str = str(self.meta.get("release", ""))
        self.towns: dict[int, dict[str, Any]] = {}
        for r in con.execute("SELECT * FROM town ORDER BY name"):
            self.towns[r["id"]] = dict(r)
        # A property counts as checked when all of it was looked at (the release's main method). Elsewhere only single
        # spots were looked at (building outlines): that says nothing about pools or decks, so it is counted apart.
        self.method: str = str(self.meta.get("method", ""))
        whole: dict[int, tuple[int, int]] = {
            r[0]: (int(r[1]), int(r[2]))
            for r in con.execute(
                f"SELECT p.town_id, {self._CHECKED} FROM parcel p JOIN result r ON r.parcel_id = p.id GROUP BY 1",
                (self.method, self.method),
            )
        }
        for tid, t in self.towns.items():
            t["checked"], t["spot_checked"] = whole.get(tid, (0, 0))
        self.villages: dict[int, list[str]] = defaultdict(list)
        for tid, v in con.execute("SELECT DISTINCT town_id, village FROM parcel WHERE village IS NOT NULL ORDER BY 2"):
            self.villages[tid].append(v)
        self._build_places()
        self._build_streets(con)

    # ---- plumbing ----------------------------------------------------------------------------------------------------

    def _conn(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            uri = f"file:{self.path.resolve()}?mode=ro&immutable=1"
            con = sqlite3.connect(uri, uri=True, check_same_thread=True)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only = 1")
            con.execute("PRAGMA cache_size = -32000")  # 32 MB page cache per thread
            self._local.con = con
        return con

    def query(self, sql: str, args: Sequence[Any] = ()) -> list[sqlite3.Row]:
        return self._conn().execute(sql, args).fetchall()

    # ---- places ------------------------------------------------------------------------------------------------------

    def _build_places(self) -> None:
        """place key -> list of (town_id, village or None). Town names, villages and the release's aliases (ZIP codes,
        village names the records do not use, village codes)."""
        places: dict[str, list[tuple[int, str | None]]] = defaultdict(list)
        for tid, t in self.towns.items():
            places[place_key(t["name"])].append((tid, None))
            for v in self.villages.get(tid, []):
                places[place_key(v)].append((tid, v))
        for alias, target in (self.meta.get("place_aliases") or {}).items():
            tid = int(target["town_id"])
            if tid in self.towns:
                places[place_key(alias) if not alias.isdigit() else alias].append((tid, target.get("village")))
        self.places = dict(places)
        self._place_keys: dict[str, object] = {k: True for k in self.places if not k.isdigit()}

    def place_matches(self, keys: Iterable[str], town_id: int, village: str | None) -> bool:
        for k in keys:
            for tid, v in self.places.get(k, []):
                if tid == town_id and (v is None or v == village):
                    return True
        return False

    def _town_hit(self, keys: Iterable[str], town_id: int) -> bool:
        return any(tid == town_id for k in keys for tid, _ in self.places.get(k, []))

    # ---- street index ------------------------------------------------------------------------------------------------

    def _build_streets(self, con: sqlite3.Connection) -> None:
        rows = con.execute(
            "SELECT DISTINCT a.street_key, p.town_id FROM address a JOIN parcel p ON p.id = a.parcel_id"
        ).fetchall()
        self.streets: list[_Street] = []
        index: dict[str, set[int]] = defaultdict(set)
        for key, tid in rows:
            toks = tuple(key.split())
            name, types, dirs, full = _parts(toks)
            i = len(self.streets)
            self.streets.append(_Street(key, tid, toks, name, types, dirs, full))
            for t in toks:
                if t not in TYPE_WORDS:
                    index[loose(t)].add(i)
                    index[loose(EXPAND.get(t, t))].add(i)
            index[name].add(i)
            index[full].add(i)
        self._index = {k: tuple(v) for k, v in index.items()}
        self._vocab = sorted(self._index)
        dels: dict[str, set[str]] = defaultdict(set)
        for w in self._vocab:
            if len(w) >= 3:
                for d in deletes(w):
                    dels[d].add(w)
        self._deletes = {k: tuple(v) for k, v in dels.items()}

    def _fuzzy_words(self, w: str) -> set[str]:
        """Vocabulary words within one edit of w (and some within two), via the deletion index."""
        out: set[str] = set()
        if w in self._index:
            out.add(w)
        if len(w) < 3:
            return out
        out.update(self._deletes.get(w, ()))  # w is a vocab word with one letter deleted
        for d in deletes(w):
            if d in self._index:
                out.add(d)  # w has one letter too many
            out.update(self._deletes.get(d, ()))  # one substitution or swap
        return out

    def _prefix_words(self, w: str, cap: int = 400) -> list[str]:
        i = bisect_left(self._vocab, w)
        out = []
        while i < len(self._vocab) and self._vocab[i].startswith(w) and len(out) < cap:
            out.append(self._vocab[i])
            i += 1
        return out

    def _candidates(self, tokens: list[str], partial: bool) -> set[int]:
        name, _, _, full = _parts(tokens)
        words = [loose(t) for t in tokens if t not in TYPE_WORDS and t not in _DIRS] or [loose(t) for t in tokens]
        found: set[int] = set()
        keys: set[str] = set()
        for i, w in enumerate(words):
            keys |= self._fuzzy_words(w)
            if partial and i == len(words) - 1 and len(w) >= 2:
                keys.update(self._prefix_words(w))
        for compact in {name, full}:
            if compact:
                keys |= self._fuzzy_words(compact)
                if partial and len(compact) >= 3:
                    keys.update(self._prefix_words(compact, 100))
        for k in keys:
            found.update(self._index.get(k, ()))
        return found

    @staticmethod
    def street_cost(tokens: list[str], s: _Street, partial: bool) -> float | None:
        """How far typed street words are from a street (0 = same name; None = not this street)."""
        toks = list(tokens)
        typed_type: str | None = None
        if len(toks) > 1 and toks[-1] not in TYPE_WORDS and s.types:
            last = toks[-1]
            hit = None
            if partial:  # "52 bridle pa" -> PATH
                hit = next((v for k, v in _LONG_TYPES.items() if k.startswith(last) and v in s.types), None)
            if hit is None and len(last) >= 4:  # "cbartway", "raod", "stret": a typo in the street type
                hit = next((v for k, v in _LONG_TYPES.items() if v in s.types and len(k) >= 4
                            and edit_distance(last, k, 1) <= 1), None)  # fmt: skip
            if hit:
                typed_type = hit
                toks = toks[:-1]
        qname, qtypes, qdirs, qfull = _parts(toks)
        if typed_type:
            qtypes = qtypes | {typed_type}
        if not qname:
            return None
        cost = ReleaseStore._name_cost(qname, s.name, partial)
        if cost is not None and qdirs != s.dirs:
            cost += 0.3 if not qdirs else 0.5 if not s.dirs else 0.8
        full_cost = ReleaseStore._name_cost(qfull, s.full, partial) if (qfull != qname or s.full != s.name) else None
        if full_cost is not None:
            full_cost += 0.1
            cost = full_cost if cost is None else min(cost, full_cost)
        if cost is None:
            return None
        if qtypes and qtypes != s.types:
            cost += 0.3 if not s.types else 0.6
        elif not qtypes and s.types:
            cost += 0.05
        return cost

    @staticmethod
    def _name_cost(q: str, s: str, partial: bool) -> float | None:
        if q == s:
            return 0.0
        if partial and len(q) >= 2 and s.startswith(q):
            return 0.25 + 0.02 * (len(s) - len(q))
        lim = _limit(max(len(q), len(s)))
        d = edit_distance(q, s, lim)
        if d <= lim:
            return 0.8 * d
        if partial and len(q) >= 5 and edit_distance(q, s[: len(q)], 1) <= 1:
            return 1.0 + 0.02 * (len(s) - len(q))
        return None

    def _streets_for(self, q: Query, k: int = 14) -> list[tuple[float, _Street]]:
        best: dict[int, float] = {}
        for n, toks in enumerate(q.readings):
            for i in self._candidates(toks, q.partial):
                c = self.street_cost(toks, self.streets[i], q.partial)
                if c is None:
                    continue
                c += 0.4 * n  # the reading with the place words kept as street words is the second choice
                if q.places and not self._town_hit(q.places, self.streets[i].town_id):
                    c += 1.0
                if c < best.get(i, 1e9):
                    best[i] = c
        ranked = sorted(best.items(), key=lambda kv: (kv[1], self.streets[kv[0]].key))[:k]
        return [(c, self.streets[i]) for i, c in ranked]

    # ---- suggest -----------------------------------------------------------------------------------------------------

    _ROW = (
        "SELECT a.parcel_id, a.number, a.unit, a.display, p.village, p.town, p.town_id, p.lon, p.lat "
        "FROM address a JOIN parcel p ON p.id = a.parcel_id WHERE a.street_key = ? AND p.town_id = ?"
    )

    def suggest(self, text: str, limit: int = 8) -> list[Suggestion]:
        q = parse_query(text, self._place_keys)
        if q.zip and q.zip in self.places:
            q.places.append(q.zip)
        if not q.street_tokens:
            return []
        # with a number, look at more streets: the one that has the number wins over a closer name without it
        streets = self._streets_for(q, 40 if q.number is not None else 14)
        scored: dict[str, tuple[float, Suggestion]] = {}
        want_unit = norm_unit(q.unit)
        for scost, s in streets:
            rows: list[tuple[sqlite3.Row, bool]] = []
            if q.number is not None:
                exact = self.query(self._ROW + " AND a.number = ?", (s.key, s.town_id, q.number.number))
                rows = [(r, True) for r in exact]
                if not exact:
                    n = q.number.number
                    up = self.query(self._ROW + " AND a.number > ? ORDER BY a.number LIMIT 4", (s.key, s.town_id, n))
                    dn = self.query(
                        self._ROW + " AND a.number < ? ORDER BY a.number DESC LIMIT 4", (s.key, s.town_id, n)
                    )
                    rows = [(r, False) for r in up + dn]
                    if not rows:
                        rows = [(r, False) for r in self.query(self._ROW + " LIMIT 4", (s.key, s.town_id))]
            else:
                # the street itself (rows without a number) first, then the lowest numbers; two queries that each
                # follow the (street_key, number) index instead of sorting every row of a long street
                none = self.query(self._ROW + " AND a.number IS NULL LIMIT ?", (s.key, s.town_id, limit))
                low = self.query(self._ROW + " AND a.number >= 1 ORDER BY a.number LIMIT ?", (s.key, s.town_id, limit))
                zero = (
                    []
                    if len(none) + len(low) >= limit
                    else self.query(self._ROW + " AND a.number = 0 LIMIT ?", (s.key, s.town_id, limit))
                )  # "0 MAIN ST"
                rows = [(r, False) for r in [*none, *low, *zero][:limit]]
            for rank, (r, num_ok) in enumerate(rows):
                cost = scost + (0.05 * rank if q.number is None else 0.0)
                if q.qualifier:
                    cost += -0.1 if q.qualifier.title() in r["display"] else 0.1
                if q.places:
                    cost += 0.0 if self.place_matches(q.places, r["town_id"], r["village"]) else 0.5
                    cost -= 0.5 if self._town_hit(q.places, r["town_id"]) and scost >= 1.0 else 0.0
                row_unit = norm_unit(r["unit"])
                if want_unit:
                    cost += 0.0 if row_unit == want_unit else 0.4
                elif row_unit:
                    cost += 0.1
                if q.number is not None and not num_ok:
                    cost += 1.5 + min(1.0, abs((r["number"] or 0) - q.number.number) / 200)
                if q.number is None:
                    cost += 0.3
                    match: Match = "close"
                elif not num_ok:
                    match = "nearby"
                else:
                    clean = scost <= 0.35 and (not q.places or self.place_matches(q.places, r["town_id"], r["village"]))
                    match = "exact" if clean and (not want_unit or row_unit == want_unit) else "close"
                sug = Suggestion(r["parcel_id"], r["display"], r["village"], r["town"], r["lon"], r["lat"], match,
                                 round(cost, 3))  # fmt: skip
                old = scored.get(r["parcel_id"])
                if old is None or cost < old[0]:
                    scored[r["parcel_id"]] = (cost, sug)
        ranked = sorted(scored.values(), key=lambda cs: (cs[0], cs[1].address))
        return [s for _, s in ranked[:limit]]

    # ---- properties --------------------------------------------------------------------------------------------------

    def parcel(self, parcel_id: str) -> sqlite3.Row | None:
        rows = self.query("SELECT * FROM parcel WHERE id = ?", (parcel_id,))
        return rows[0] if rows else None

    def result(self, parcel_id: str) -> sqlite3.Row | None:
        rows = self.query("SELECT * FROM result WHERE parcel_id = ?", (parcel_id,))
        return rows[0] if rows else None

    def findings(self, parcel_id: str) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM finding WHERE parcel_id = ? ORDER BY level = 'likely' DESC, confidence DESC, id",
            (parcel_id,),
        )

    def photos(self, parcel_id: str) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM photo WHERE parcel_id = ? ORDER BY view", (parcel_id,))

    def photo(self, parcel_id: str, view: int) -> sqlite3.Row | None:
        rows = self.query("SELECT * FROM photo WHERE parcel_id = ? AND view = ?", (parcel_id, view))
        return rows[0] if rows else None

    def at(self, lon: float, lat: float, limit: int = 5) -> list[sqlite3.Row]:
        """Parcels whose polygon contains the point, smallest first (a condominium lot inside a larger one)."""
        rows = self.query(
            "SELECT p.* FROM parcel_rtree r JOIN parcel p ON p.rowid = r.rid "
            "WHERE r.min_lon <= ? AND r.max_lon >= ? AND r.min_lat <= ? AND r.max_lat >= ? LIMIT 200",
            (lon, lon, lat, lat),
        )
        hits = [r for r in rows if contains(json.loads(r["geometry"]), lon, lat)]
        return sorted(hits, key=lambda r: r["area_sqft"])[:limit]

    # ---- lists -------------------------------------------------------------------------------------------------------

    def _where(self, f: Filters) -> tuple[str, list[Any]]:
        where = ["r.status IN ('changed', 'unsure')"]
        args: list[Any] = []
        if f.level == "likely":
            where.append("m.likely = 1")
        if f.town_id is not None:
            where.append("p.town_id = ?")
            args.append(f.town_id)
        if f.village:
            where.append("p.village = ?")
            args.append(f.village)
        if f.min_area is not None:
            where.append("m.area_sqft >= ?")
            args.append(f.min_area)
        if f.max_area is not None:
            where.append("m.area_sqft <= ?")
            args.append(f.max_area)
        if f.bbox is not None:
            w, s, e, n = f.bbox
            where.append("p.lon BETWEEN ? AND ? AND p.lat BETWEEN ? AND ?")
            args += [w, e, s, n]
        if f.only_ids is not None:
            ids = sorted(f.only_ids) or [""]
            where.append(f"r.parcel_id IN ({','.join('?' * len(ids))})")
            args += ids
        if f.except_ids:
            ids = sorted(f.except_ids)
            where.append(f"r.parcel_id NOT IN ({','.join('?' * len(ids))})")
            args += ids
        return " AND ".join(where), args

    _ORDER: ClassVar[dict[str, str]] = {
        "best": "m.likely DESC, m.confidence DESC, coalesce(m.area_sqft, 0) DESC, r.parcel_id",
        "size": "coalesce(m.area_sqft, 0) DESC, m.likely DESC, m.confidence DESC, r.parcel_id",
        "address": "p.town, p.address, r.parcel_id",
    }

    def _base(self, f: Filters) -> tuple[str, list[Any]]:
        """FROM and WHERE of a list. `m` sums up the findings the list is about (all, or those of the asked kinds):
        a "Pools" list must not call a property likely, big or certain because of its new garage. When one of them is
        likely, only the likely ones count for the size and the confidence."""
        marks = f"WHERE kind IN ({','.join('?' * len(f.kinds))})" if f.kinds else ""
        match = (
            "SELECT parcel_id, max(level = 'likely') AS likely, "
            "CASE WHEN max(level = 'likely') THEN max(CASE WHEN level = 'likely' THEN confidence END) "
            "ELSE max(confidence) END AS confidence, "
            "CASE WHEN max(level = 'likely') THEN sum(CASE WHEN level = 'likely' THEN area_sqft END) "
            f"ELSE sum(area_sqft) END AS area_sqft FROM finding {marks} GROUP BY parcel_id"
        )
        where, args = self._where(f)
        base = (
            f"FROM ({match}) m JOIN result r ON r.parcel_id = m.parcel_id "
            f"JOIN parcel p ON p.id = r.parcel_id WHERE {where}"
        )
        return base, [*f.kinds, *args]

    def changes(self, f: Filters, limit: int = 50, offset: int = 0) -> tuple[int, int, list[sqlite3.Row]]:
        """(total, likely, page of rows) for the filters. status, confidence and area_sqft of a row are about the
        findings that match the filters (see _base)."""
        base, args = self._base(f)
        total, likely = self.query(f"SELECT count(*), coalesce(sum(m.likely), 0) {base}", args)[0]
        rows = self.query(
            "SELECT r.parcel_id, CASE WHEN m.likely THEN 'changed' ELSE 'unsure' END AS status, r.summary, "
            "m.confidence, r.score, m.area_sqft, r.kinds, r.n_findings, r.method, "
            f"p.address, p.village, p.town, p.town_id, p.lon, p.lat {base} "
            f"ORDER BY {self._ORDER[f.sort]} LIMIT ? OFFSET ?",
            [*args, limit, offset],
        )
        return int(total), int(likely), rows

    def coverage(self, f: Filters) -> tuple[int, int, int]:
        """(properties checked as a whole, properties with spot checks only, all properties) of the list's town or
        village, or of all towns: what a list can know about. Without this, an empty list of an unchecked town would
        look like "no change"."""
        where: list[str] = ["1"]
        args: list[Any] = [self.method, self.method]
        if f.town_id is not None:
            where.append("p.town_id = ?")
            args.append(f.town_id)
        if f.village:
            where.append("p.village = ?")
            args.append(f.village)
        key = (f.town_id, f.village)
        if key not in self._coverage:
            row = self.query(
                f"SELECT {self._CHECKED}, count(*) FROM parcel p "
                f"LEFT JOIN result r ON r.parcel_id = p.id WHERE {' AND '.join(where)}",
                args,
            )[0]
            if len(self._coverage) >= 500:  # a village is any text of the request: do not let it fill the memory
                self._coverage.clear()
            self._coverage[key] = (int(row[0]), int(row[1]), int(row[2]))
        return self._coverage[key]

    def iter_changes(self, f: Filters, batch: int = 500) -> Iterable[sqlite3.Row]:
        """Every matching row in order, in batches (CSV export, map points)."""
        offset = 0
        while True:
            _, _, rows = self.changes(f, batch, offset)
            yield from rows
            if len(rows) < batch:
                return
            offset += batch

    def matching_findings(self, parcel_ids: Sequence[str], kinds: Sequence[str] = ()) -> dict[str, list[sqlite3.Row]]:
        """The findings of each parcel (only the asked kinds, if any), likely first, then by confidence: the first one
        is where to look on a card."""
        out: dict[str, list[sqlite3.Row]] = {}
        marks = f"AND kind IN ({','.join('?' * len(kinds))}) " if kinds else ""
        for i in range(0, len(parcel_ids), 500):
            chunk = list(parcel_ids[i : i + 500])
            rows = self.query(
                f"SELECT * FROM finding WHERE parcel_id IN ({','.join('?' * len(chunk))}) {marks}"
                "ORDER BY parcel_id, level = 'likely' DESC, confidence DESC, id",
                [*chunk, *kinds],
            )
            for r in rows:
                out.setdefault(r["parcel_id"], []).append(r)
        return out

    def best_findings(self, parcel_ids: Sequence[str]) -> dict[str, sqlite3.Row]:
        """The first finding of each parcel."""
        return {pid: rows[0] for pid, rows in self.matching_findings(parcel_ids).items()}

    def kinds(self) -> list[dict[str, Any]]:
        """Every kind of the contract and of the data, with the number of properties that have one."""
        counts = {k: n for k, n in self.query("SELECT kind, count(DISTINCT parcel_id) FROM finding GROUP BY kind")}
        labels = dict(KIND_LABELS)
        for k, lab in self.query("SELECT kind, min(label) FROM finding GROUP BY kind"):
            labels.setdefault(k, lab)
        return [{"kind": k, "label": labels[k], "count": int(counts.get(k, 0))} for k in labels]


def focus_box(shape: list[list[float]] | None, pad: float = 0.08) -> dict[str, float] | None:
    """Bounding box of a finding's shape (picture fractions) with some margin, clipped to the picture."""
    if not shape:
        return None
    xs = [p[0] for p in shape]
    ys = [p[1] for p in shape]
    x0, x1 = max(0.0, min(xs) - pad), min(1.0, max(xs) + pad)
    y0, y1 = max(0.0, min(ys) - pad), min(1.0, max(ys) + pad)
    if not (math.isfinite(x0) and x1 > x0 and y1 > y0):
        return None
    return {"x": round(x0, 4), "y": round(y0, 4), "w": round(x1 - x0, 4), "h": round(y1 - y0, 4)}
