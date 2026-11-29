"""Area questions in words ("pools in Hyannis", "new houses over 2,000 sq ft in Chatham") -> list filters.

This is the deterministic reader: it only knows the release's own towns, villages and place aliases, and the
contract's kinds with the everyday words for them. GET /search uses it when Claude is not available, too slow or
answers badly, and to check Claude's answer (earthgrep_api.assessor). Nothing here is a stored search: the word lists
are vocabulary of the contract's kinds."""

import re
from dataclasses import dataclass, field
from typing import Literal

from earthgrep.assessor.address import _near_place, _split_words, canonical_tokens, loose

Review = Literal["confirmed", "dismissed", "follow_up", "none", "reviewed"]
REVIEWS: tuple[str, ...] = ("confirmed", "dismissed", "follow_up", "none", "reviewed")
SQFT_PER_M2 = 10.763910416709722

# How a list of one kind is called on the screen ("Pools in Hyannis"); a kind that is not here keeps its label.
PLURAL: dict[str, str] = {
    "new_building": "New buildings",
    "addition": "Additions",
    "outbuilding": "Garages and outbuildings",
    "pool": "Pools",
    "deck": "Decks, porches and patios",
    "paving": "Driveways and paving",
    "dock": "Docks and piers",
    "demolition": "Buildings removed",
    "other": "Other changes",
}

# Everyday words for the contract's kinds (singular, lower case; plurals are handled by the reader).
KIND_WORDS: dict[str, tuple[str, ...]] = {
    "new_building": (
        "new building",
        "new house",
        "new home",
        "new construction",
        "new dwelling",
        "rebuild",
        "teardown",
        "tear down",
        "new structure",
        "new residence",
        "new cottage",
    ),
    "addition": ("addition", "extension", "expansion", "bigger house", "enlarged", "add-on", "bump out"),
    "outbuilding": (
        "outbuilding",
        "garage",
        "shed",
        "barn",
        "pool house",
        "guest house",
        "carriage house",
        "accessory building",
        "accessory dwelling",
        "adu",
        "studio",
        "cabana",
        "workshop",
    ),
    "pool": ("pool", "swimming pool", "hot tub", "spa"),
    "deck": ("deck", "porch", "patio", "veranda", "terrace", "pergola"),
    "solar": ("solar", "solar panel", "panel", "photovoltaic", "pv"),
    "paving": ("paving", "driveway", "parking", "paved", "pavement", "asphalt", "parking lot"),
    "dock": ("dock", "pier", "float", "wharf", "boardwalk"),
    "demolition": ("demolition", "demolished", "removed", "torn down", "knocked down", "razed", "gone"),
    "site_work": (
        "site work",
        "construction",
        "under construction",
        "foundation",
        "cleared",
        "clearing",
        "excavation",
        "building site",
        "work in progress",
    ),
    "other": ("other change", "other"),
}
_LIKELY = ("likely", "sure", "certain", "confident", "high confidence", "definite", "clear")
_REVIEW_WORDS: dict[str, tuple[str, ...]] = {
    "none": ("not reviewed", "unreviewed", "not yet reviewed", "no review", "to review", "not checked by me"),
    "follow_up": ("follow up", "follow-up", "followup", "flagged", "to visit", "site visit"),
    "confirmed": ("confirmed",),
    "dismissed": ("dismissed", "rejected"),
    "reviewed": ("reviewed", "already reviewed"),
}
_SIZE = re.compile(
    r"(?P<op>over|more than|bigger than|larger than|greater than|above|at least|min(?:imum)?|>=?|under|less than|"
    r"smaller than|below|at most|max(?:imum)?|<=?|up to)\s*(?P<n>\d[\d,.]*)\s*(?P<k>k\b)?\s*"
    r"(?P<u>sq\.?\s*ft|sq\.?\s*feet|square\s+f(?:ee|oo)t|sf\b|ft2|ft²|sqft|square\s+met(?:er|re)s?|sq\.?\s*m\b|m2|m²)?",
    re.IGNORECASE,
)
_BETWEEN = re.compile(
    r"between\s*(?P<a>\d[\d,.]*)\s*(?:and|-|to)\s*(?P<b>\d[\d,.]*)\s*"
    r"(?P<u>sq\.?\s*ft|square\s+feet|sf\b|sqft|square\s+met(?:er|re)s?|m2|m²)?",
    re.IGNORECASE,
)


@dataclass
class AreaFilters:
    """The contract's `Filters`."""

    kinds: list[str] = field(default_factory=list)
    town_id: int | None = None
    village: str | None = None
    min_area: float | None = None
    max_area: float | None = None
    level: Literal["likely"] | None = None
    review: str | None = None
    sort: Literal["best", "size", "address"] = "best"

    def empty(self) -> bool:
        return not (
            self.kinds
            or self.town_id is not None
            or self.village
            or self.min_area is not None
            or self.max_area is not None
            or self.level
            or self.review
            or self.sort != "best"
        )


@dataclass(frozen=True)
class Place:
    town_id: int
    town: str
    village: str | None


class AreaReader:
    """Reads area questions with the vocabulary of one release."""

    def __init__(
        self,
        towns: dict[int, str],
        villages: dict[int, list[str]],
        kind_labels: dict[str, str],
        aliases: dict[str, tuple[int, str | None]] | None = None,
    ) -> None:
        self.towns = towns
        self.kind_labels = kind_labels
        self.places: dict[str, Place] = {}
        for tid, name in towns.items():
            self.places[self._key(name)] = Place(tid, name, None)
        for tid, vs in villages.items():
            for v in vs:
                if self._key(v) != self._key(towns.get(tid, "")):
                    self.places.setdefault(self._key(v), Place(tid, towns[tid], v))
        for alias, (tid, v) in (aliases or {}).items():
            if tid in towns and not alias.isdigit() and len(alias) > 2:
                self.places.setdefault(self._key(alias), Place(tid, towns[tid], v))
        words: list[tuple[str, str]] = []
        for kind, ws in KIND_WORDS.items():
            if kind in kind_labels:
                words += [(self._stem(w), kind) for w in ws]
        for kind, label in kind_labels.items():
            words.append((self._stem(label), kind))
        # longest first: "pool house" is an outbuilding, not a pool
        self.kind_words = sorted(set(words), key=lambda wk: -len(wk[0]))

    @staticmethod
    def _key(name: str) -> str:
        return " ".join(loose(t) for t in canonical_tokens(_split_words(name)))

    @staticmethod
    def _stem(text: str) -> str:
        words = re.findall(r"[a-z0-9²-]+", text.lower())
        out = []
        for w in words:
            if len(w) > 4 and w.endswith("ies"):
                w = w[:-3] + "y"
            elif len(w) > 3 and w.endswith(("ches", "shes", "sses")):
                w = w[:-2]
            elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
                w = w[:-1]
            out.append(w)
        return " " + " ".join(out) + " "

    def place(self, text: str) -> Place | None:
        """The longest town or village name in the text (one typo allowed in words of 5+ letters)."""
        words = _split_words(text)
        best: tuple[int, Place] | None = None
        for n in (4, 3, 2, 1):
            for i in range(len(words) - n + 1):
                k = " ".join(loose(t) for t in canonical_tokens(words[i : i + n]))
                hit = self.places.get(k)
                if hit is None and len(k) >= 5:
                    hit = next((p for pk, p in self.places.items() if _near_place(k, pk)), None)
                if hit and (best is None or n > best[0]):
                    best = (n, hit)
            if best:
                return best[1]
        return None

    def read(self, text: str) -> tuple[AreaFilters, bool]:
        """(filters, understood). Understood = at least one filter came from the words."""
        f = AreaFilters()
        low = " " + re.sub(r"\s+", " ", text.lower().replace("’", "'")) + " "  # noqa: RUF001
        stem = self._stem(low)
        taken = stem
        found: list[tuple[int, str]] = []  # (position in the text, kind): kinds in the order they were asked
        for w, kind in self.kind_words:
            at = taken.find(w)
            if at >= 0:
                found.append((at, kind))
                taken = taken.replace(w, " " + "#" * (len(w) - 2) + " ")
        for _, kind in sorted(found):
            if kind not in f.kinds:
                f.kinds.append(kind)
        p = self.place(text)
        if p:
            f.town_id, f.village = p.town_id, p.village
        m = _BETWEEN.search(low)
        if m:
            unit = 1.0 if not m.group("u") or "f" in m.group("u").lower() else SQFT_PER_M2
            f.min_area, f.max_area = _n(m.group("a")) * unit, _n(m.group("b")) * unit
        else:
            for m in _SIZE.finditer(low):
                n = _n(m.group("n")) * (1000 if m.group("k") else 1)
                u = (m.group("u") or "").lower()
                if not u and n < 50:
                    continue  # "over 2 years", "at least 3": not an area
                n = n * (SQFT_PER_M2 if u and "f" not in u else 1.0)
                if (
                    m.group("op")
                    .lower()
                    .startswith(("under", "less", "smaller", "below", "at most", "max", "<", "up to"))
                ):
                    f.max_area = round(n, 1)
                else:
                    f.min_area = round(n, 1)
        if any(f" {w} " in low for w in _LIKELY):
            f.level = "likely"
        for review, ws in _REVIEW_WORDS.items():
            if any(w in low for w in ws):
                f.review = review
                break
        if re.search(r"\b(biggest|largest|by size|large first|size)\b", low):
            f.sort = "size"
        elif re.search(r"\b(by address|alphabetical|by street|a-z)\b", low):
            f.sort = "address"
        elif re.search(r"\b(big|large|huge)\b", low) and f.min_area is None:
            f.sort = "size"
        return f, not f.empty()

    def words(self, f: AreaFilters) -> str:
        """The filters in words, for the screen: "Pools in Hyannis, over 500 sq ft"."""
        if f.kinds:
            labels = [PLURAL.get(k) or self.kind_labels.get(k, k.replace("_", " ")) for k in f.kinds]
            head = "; ".join([labels[0], *(x.lower() for x in labels[1:])])
            head = head[0].upper() + head[1:]
        else:
            head = "All changes"
        parts = [head]
        if f.village:
            parts.append(f"in {f.village}")
        elif f.town_id is not None and f.town_id in self.towns:
            parts.append(f"in {self.towns[f.town_id]}")
        out = " ".join(parts)
        extra = []
        if f.min_area is not None and f.max_area is not None:
            extra.append(f"{f.min_area:,.0f} to {f.max_area:,.0f} sq ft")
        elif f.min_area is not None:
            extra.append(f"over {f.min_area:,.0f} sq ft")
        elif f.max_area is not None:
            extra.append(f"under {f.max_area:,.0f} sq ft")
        if f.level == "likely":
            extra.append("likely only")
        if f.review:
            extra.append(
                {"none": "not reviewed", "reviewed": "reviewed", "follow_up": "marked follow up"}.get(
                    f.review, f.review
                )
            )
        if f.sort == "size":
            extra.append("largest first")
        elif f.sort == "address":
            extra.append("by address")
        return out + (", " + ", ".join(extra) if extra else "")


def _n(s: str) -> float:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return 0.0
