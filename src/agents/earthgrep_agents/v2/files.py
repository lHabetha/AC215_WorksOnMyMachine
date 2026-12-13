"""The files make_file writes from a search round (earthgrep.results_export rows): a PDF report, CSV, GeoJSON.

The PDF has the title and scope line, the agent's summary, the round's counts by tier and a table of the places in
the file (ref, tier, check score, coordinates, region, area, Haiku's reason, a Google Maps link), with the required
attribution on page 1. CSV and GeoJSON hold the same places with every export column plus the map link. Only data
from the store goes in; the agent's own words are the summary, printed as plain text (never markup).

PDF text uses the core Helvetica font, so text is folded to Latin-1 first (dashes, quotes, accents; anything else
becomes "?"): no font file ships with the image.
"""

import csv
import io
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fpdf import FPDF
from fpdf.fonts import FontFace

from earthgrep.agent_schemas import TIER_ORDER, FileFormat, ShowFilter, Tier
from earthgrep.links import gmaps_link
from earthgrep.results_export import ATTRIBUTION, columns

TIER_WORDS = {  # as the app says them (frontend lib/words.ts TIER_WORDS)
    Tier.sure_yes: "Sure",
    Tier.likely_yes: "Probably",
    Tier.unsure: "Unsure",
    Tier.unchecked: "Not checked",
    Tier.likely_no: "Probably not",
    Tier.sure_no: "Sure not",
}
FILTER_WORDS = {
    ShowFilter.default: "every place except the sure-not ones",
    ShowFilter.all: "every place of the round",
    ShowFilter.sure: "the sure and probable matches",
}
_FOLD = str.maketrans({  # typographic punctuation and spaces, and letters NFKD cannot take apart
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2013": "-",
    "\u2014": "-", "\u2212": "-", "\u2026": "...", "\u2022": "*", "\u2192": "->", "\u2190": "<-", "\u2248": "~",
    "\u2264": "<=", "\u2265": ">=", "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u0141": "L", "\u0142": "l",
})  # fmt: skip


@dataclass(frozen=True)
class Report:
    title: str  # "Golf courses"
    scope_line: str  # "Middlesex County, MA · 2025 · 40 m"
    round: int
    type: str  # initial | refine
    made_at: datetime
    rows: Sequence[Mapping[str, Any]]  # the places in the file, rank order (results_export.export_rows)
    total: int  # results in the round
    counts: Mapping[Tier, int] = field(default_factory=dict)  # the whole round by tier
    filter: ShowFilter = ShowFilter.default
    summary: str = ""  # the agent's words


def latin1(text: str) -> str:
    """Text the core PDF fonts can draw: typographic punctuation to ASCII, accents kept where Latin-1 has them."""
    s = unicodedata.normalize("NFC", text.translate(_FOLD))
    out = []
    for ch in s:
        if ord(ch) < 256:
            out.append(ch)
            continue
        base = unicodedata.normalize("NFKD", ch).encode("latin-1", "ignore").decode("latin-1")
        out.append(base or "?")
    return "".join(out)


def file_name(title: str, round_n: int, fmt: FileFormat) -> str:
    """'earthgrep-golf-courses-round-2.pdf', as the app's Export names its files."""
    ascii_title = unicodedata.normalize("NFKD", latin1(title)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:60].strip("-")
    return f"earthgrep-{slug or 'search'}-round-{round_n}.{fmt.value}"


def map_link(row: Mapping[str, Any]) -> str:
    return gmaps_link(float(row["lat"]), float(row["lon"]))


def facts_line(rep: Report) -> str:
    """'Round 2 (refined) of 100 results: 31 sure, 12 probably, ...' from the data."""
    kind = "refined" if rep.type == "refine" else "first search"
    parts = [f"{rep.counts[t]} {TIER_WORDS[t].lower()}" for t in TIER_ORDER if rep.counts.get(t)]
    tail = f": {', '.join(parts)}" if parts else ""
    return f"Round {rep.round} ({kind}) has {rep.total} results{tail}."


def capacity_text(r: Mapping[str, Any]) -> str:
    """'690 MW (EIA-860M Oct 2026, 2024)' or '15.8 MW estimated (10.7-23.1)' for the PDF table."""
    mw = float(r["capacity_mw"])
    if r.get("capacity_estimate"):
        lo, hi = r.get("capacity_low_mw"), r.get("capacity_high_mw")
        rng = f" ({float(lo):.3g}-{float(hi):.3g})" if lo is not None and hi is not None else ""
        return f"{mw:.3g} MW estimated{rng}"
    year = f", {r['first_year']}" if r.get("first_year") else ""
    return f"{mw:.4g} MW ({r.get('capacity_source') or 'registry'}{year})"


def _fmt(x: Any, digits: int | None = None) -> str:
    if x is None or x == "":
        return ""
    return f"{float(x):.{digits}f}" if digits is not None else str(x)


class _Pdf(FPDF):
    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("helvetica", size=7)
        self.set_text_color(110)
        self.cell(0, 5, f"Earthgrep  |  page {self.page_no()} of {{nb}}", align="C")


def to_pdf(rep: Report, compress: bool = True) -> bytes:
    pdf = _Pdf(format="A4")
    pdf.set_compression(compress)
    pdf.set_creation_date(rep.made_at)
    pdf.set_title(latin1(f"{rep.title} - {rep.scope_line}"))
    pdf.set_author("Earthgrep")
    pdf.set_margins(10, 12, 10)
    pdf.set_auto_page_break(True, margin=16)
    pdf.add_page()
    w = pdf.epw

    pdf.set_font("helvetica", "B", 16)
    pdf.multi_cell(w, 8, latin1(rep.title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=10)
    pdf.set_text_color(90)
    made = rep.made_at.strftime("%-d %b %Y, %H:%M UTC")
    pdf.multi_cell(w, 5, latin1(f"{rep.scope_line}  |  made {made}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0)
    pdf.ln(3)

    pdf.set_font("helvetica", "B", 12)
    pdf.cell(w, 7, "Summary", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=10)
    for para in [p for p in re.split(r"\n\s*\n", rep.summary.strip()) if p.strip()]:
        pdf.multi_cell(w, 5, latin1(" ".join(para.split())), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1.5)
    pdf.multi_cell(w, 5, latin1(facts_line(rep)), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.set_draw_color(190)
    pdf.set_font("helvetica", "B", 12)
    pdf.cell(w, 7, "Counts by tier", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=10)
    with pdf.table(col_widths=(40, 25), width=65, align="LEFT", line_height=5.5,
                   headings_style=FontFace(emphasis="BOLD"), text_align=("LEFT", "RIGHT")) as t:  # fmt: skip
        head = t.row()
        head.cell("Tier")
        head.cell("Places")
        for tier in TIER_ORDER:
            if rep.counts.get(tier):
                row = t.row()
                row.cell(TIER_WORDS[tier])
                row.cell(str(rep.counts[tier]))
        row = t.row()
        row.cell("All results")
        row.cell(str(rep.total))
    pdf.ln(3)

    pdf.set_font("helvetica", "B", 12)
    pdf.cell(w, 7, f"Places ({len(rep.rows)}: {FILTER_WORDS[rep.filter]})", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=7.5)
    heads = ("Ref", "Tier", "Check", "Lat, lon", "Region", "Area ha", "Why (image check)", "Map")
    order = sorted(rep.rows, key=lambda r: (TIER_ORDER.index(Tier(r["tier"])), r["rank"]))
    with pdf.table(col_widths=(13, 19, 11, 31, 15, 14, 73, 14), line_height=3.8, padding=1,
                   headings_style=FontFace(emphasis="BOLD"), repeat_headings=1,
                   text_align=("LEFT", "LEFT", "RIGHT", "LEFT", "LEFT", "RIGHT", "LEFT", "LEFT")) as t:  # fmt: skip
        head = t.row()
        for h in heads:
            head.cell(h)
        for r in order:
            row = t.row()
            row.cell(str(r["ref"]))
            row.cell(TIER_WORDS[Tier(r["tier"])])
            row.cell(_fmt(r["check_score"], 1))
            row.cell(f"{float(r['lat']):.5f}, {float(r['lon']):.5f}")
            row.cell(latin1(_fmt(r.get("region"))))
            row.cell("" if r.get("area_m2") is None else f"{float(r['area_m2']) / 10_000:.1f}")
            why = " ".join(str(r.get("reason") or "").split())
            if r.get("capacity_mw") is not None:  # a show with an energy filter: the plant's capacity first
                why = f"{capacity_text(r)}. {why}".strip()
            row.cell(latin1(why if len(why) <= 160 else why[:157] + "..."))
            row.cell("open", link=map_link(r))
    pdf.ln(4)
    pdf.set_font("helvetica", size=7.5)
    pdf.set_text_color(90)
    notes = (
        "Places are the closest matches in yearly satellite embeddings (40 m or 320 m cells), each checked by an "
        "image model; tiers are its judgement, not verified facts. Check any place with its map link.",
        ATTRIBUTION,
    )
    for note in notes:
        pdf.multi_cell(w, 3.8, latin1(note), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def to_csv(rows: Sequence[Mapping[str, Any]]) -> bytes:
    buf = io.StringIO()
    wr = csv.DictWriter(
        buf, fieldnames=(*columns(list(rows)), "google_maps"), lineterminator="\n", extrasaction="ignore"
    )
    wr.writeheader()
    wr.writerows({k: ("" if v is None else v) for k, v in {**r, "google_maps": map_link(r)}.items()} for r in rows)
    return buf.getvalue().encode()


def to_geojson(rep: Report) -> bytes:
    cols = columns(rep.rows)
    features = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
         "properties": {**{k: r.get(k) for k in cols if k not in ("lon", "lat")}, "google_maps": map_link(r)}}
        for r in rep.rows
    ]  # fmt: skip
    doc = {
        "type": "FeatureCollection", "title": rep.title, "scope": rep.scope_line, "round": rep.round,
        "attribution": ATTRIBUTION, "features": features,
    }  # fmt: skip
    return json.dumps(doc, ensure_ascii=False, indent=1).encode()


def build(fmt: FileFormat, rep: Report) -> bytes:
    if fmt is FileFormat.pdf:
        return to_pdf(rep)
    if fmt is FileFormat.csv:
        return to_csv(rep.rows)
    return to_geojson(rep)
