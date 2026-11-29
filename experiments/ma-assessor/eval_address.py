"""Address search evaluation on the real tables: sample addresses over all 15 towns, rewrite each in the ways people
write them, and measure whether ReleaseStore.suggest finds the parcel (top 1 and top 5) and how fast.

    uv run python experiments/ma-assessor/eval_address.py --release ~/earthgrep-work/ma-data/release-dev \
        --base ~/earthgrep-work/ma-data/base --seed 1 [--n 3000] [--json out.json] [--show-misses 20]

Runs in the product workspace (Python 3.14; pandas and pyarrow come with earthgrep-common). The rewrites are built
from the raw MassGIS columns with their own small rules, not with earthgrep.assessor.address, so the test does not
just repeat the parser. A case is a hit when any parcel with the same SITE_ADDR in the same town is returned (the same
address text on several parcels). Seed 1 was used for tuning; report a second seed as the held-out check.

Rewrite groups: `exact` = the same meaning in another form; `typo` = one letter wrong in the street name;
`prefix` = typeahead (number and the first letters of the street)."""

import argparse
import json
import random
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "common"))
from earthgrep.assessor.store import ReleaseStore  # noqa: E402

LONG = {"ST": "Street", "RD": "Road", "AVE": "Avenue", "AV": "Avenue", "LN": "Lane", "DR": "Drive", "CIR": "Circle",
        "CT": "Court", "PL": "Place", "TER": "Terrace", "TERR": "Terrace", "HWY": "Highway", "BLVD": "Boulevard",
        "EXT": "Extension", "PT": "Point", "WY": "Way", "TRL": "Trail", "LNDG": "Landing", "CR": "Circle"}  # fmt: skip
SHORT = {v.upper(): k for k, v in LONG.items() if k not in ("AV", "TERR", "WY", "CR")}
DIRS = {"N": "North", "S": "South", "E": "East", "W": "West", "NO": "North", "SO": "South"}
ORD = {"FIRST": "1st", "SECOND": "2nd", "THIRD": "3rd", "FOURTH": "4th", "FIFTH": "5th", "1ST": "First",
       "2ND": "Second", "3RD": "Third", "4TH": "Fourth", "5TH": "Fifth"}  # fmt: skip
DENNIS_CODES = {"DE": "Dennis", "ED": "East Dennis", "WD": "West Dennis", "SD": "South Dennis", "DP": "Dennis Port"}
EXACT = ["as_is", "lower", "suffix_long", "suffix_short", "no_suffix", "town", "village", "town_not_village",
         "no_comma", "zip_state", "place_first", "cape_cod", "direction", "saint", "route", "ordinal",
         "apostrophe", "unit_style", "spaces"]  # fmt: skip


def title(s: str) -> str:
    return " ".join(w[:1].upper() + w[1:].lower() if not any(c.isdigit() for c in w) else w for w in s.split())


def clean_street(full: str, town_id: int) -> str:
    s = re.sub(r"\([^)]*\)?", " ", full.upper())
    s = s.split("/")[0]
    s = re.sub(r"\s+", " ", s).strip(" ,.")
    if town_id == 75:
        s = re.sub(r"(\s+(DE|ED|WD|SD|DP|UK))+$", "", s)
    s = re.sub(r"\s*(,|-)?\s*(#|\bUNIT\b|\bLOT\b)\s*\S+$", "", s)
    return s.replace(".", "").strip()


def typo(word: str, rng: random.Random) -> str:
    i = rng.randrange(1, len(word) - 1)
    op = rng.choice(["swap", "drop", "sub", "add"])
    letters = "abcdefghijklmnopqrstuvwxyz"
    if op == "swap":
        return word[:i] + word[i + 1] + word[i] + word[i + 2 :]
    if op == "drop":
        return word[:i] + word[i + 1 :]
    if op == "sub":
        c = rng.choice([x for x in letters if x != word[i].lower()])
        return word[:i] + c + word[i + 1 :]
    return word[:i] + rng.choice(letters) + word[i:]


def rewrites(rec: dict, rng: random.Random) -> list[tuple[str, str]]:
    town, tid = rec["town"], rec["town_id"]
    num = (rec["ADDR_NUM"] or "").strip()
    num = re.sub(r"\s*&\s*", "-", num).replace(" ", "")
    loc = (rec["LOCATION"] or "").strip()
    street = clean_street(rec["FULL_STR"] or "", tid)
    if not street:
        return []
    village = rec["village"]
    unit = None
    m = re.match(r"^\s*\d+\s*-\s*([A-Z0-9-]+)\s+", rec["SITE_ADDR"].upper())
    if m:
        unit = m.group(1)
    elif loc and not loc.isdigit() and loc not in ("OFF", "REAR", "R"):
        unit = loc
    n = num if num else ""
    words = street.split()
    st = title(street)
    place = village or town
    out = [("as_is", rec["SITE_ADDR"]), ("lower", rec["SITE_ADDR"].lower())]
    base = f"{n} {st}".strip()
    if unit:
        out.append(("unit_style", f"{n} {st} Unit {unit}, {town}"))
        out.append(("unit_style", f"{n} {st} #{unit}"))
    if words[-1] in LONG:
        out.append(("suffix_long", f"{n} {title(' '.join(words[:-1]))} {LONG[words[-1]]}".strip()))
    if words[-1] in SHORT:
        out.append(("suffix_short", f"{n} {title(' '.join(words[:-1]))} {SHORT[words[-1]].title()}".strip()))
    if len(words) > 1 and (words[-1] in LONG or words[-1] in SHORT):
        out.append(("no_suffix", f"{n} {title(' '.join(words[:-1]))}, {place}".strip()))
    out += [("town", f"{base}, {town}"), ("village", f"{base}, {place}"), ("no_comma", f"{base} {place} MA"),
            ("place_first", f"{place}, {base}"), ("cape_cod", f"{base}, {town}, Cape Cod, MA")]  # fmt: skip
    if village and village.upper() != town.upper():
        out.append(("town_not_village", f"{base}, {town}"))
    zip_ = rec.get("ZIP")
    out.append(("zip_state", f"{base}, {place}, MA {zip_}" if zip_ else f"{base}, {place}, Massachusetts"))
    if any(w in DIRS for w in words):
        out.append(("direction", f"{n} {' '.join(DIRS.get(w, w.title()) for w in words)}"))
    if "SAINT" in words or (words[0] == "ST" and len(words) > 2):
        out.append(("saint", f"{n} {' '.join('St' if w == 'SAINT' else 'Saint' if w == 'ST' and i == 0 else w.title() for i, w in enumerate(words))}"))  # noqa: E501
    m = re.match(r"^(ROUTE|RTE|RT)\s+(\d+[A-Z]?)\b(.*)$", street)
    if m:
        word = {"ROUTE": "Rte", "RTE": "Route", "RT": "Route"}[m.group(1)]
        out.append(("route", f"{n} {word} {m.group(2)}{title(m.group(3))}".strip()))
        out.append(("route", f"{n} MA-{m.group(2)}{title(m.group(3))}, {town}".strip()))
    if any(w in ORD for w in words):
        out.append(("ordinal", f"{n} {' '.join(ORD.get(w, w.title()) for w in words)}"))
    if "'" in street:
        out.append(("apostrophe", f"{n} {title(street.replace(chr(39), ''))}"))
    elif any(re.fullmatch(r"[A-Z]{3,}S", w) for w in words[:-1]):
        w = next(w for w in words[:-1] if re.fullmatch(r"[A-Z]{3,}S", w))
        out.append(("apostrophe", f"{n} {title(street.replace(w, w[:-1] + chr(39) + 'S'))}"))
    out.append(("spaces", f"  {n}   {st.lower()} ,,  {place}  "))
    long_words = [i for i, w in enumerate(words) if len(w) >= 4 and w.isalpha() and w not in SHORT and w not in LONG]
    if long_words:
        i = rng.choice(long_words)
        tw = list(words)
        tw[i] = typo(tw[i].lower(), rng)
        out.append(("typo", f"{n} {' '.join(x.lower() for x in tw)}, {place}".strip()))
    if len(street) >= 6:
        k = rng.randint(3, min(8, len(street) - 1))
        out.append(("prefix", f"{n} {street[:k].lower()}".strip()))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", type=Path, required=True)
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--show-misses", type=int, default=0)
    ap.add_argument("--only")
    args = ap.parse_args()

    cols = ["LOC_ID", "SITE_ADDR", "ADDR_NUM", "FULL_STR", "LOCATION", "CITY", "ZIP", "town_id"]
    rec = pd.read_parquet(args.base / "records.parquet", columns=cols)
    store = ReleaseStore(args.release / "assessor.sqlite")
    pv = {r["id"]: (r["town"], r["village"]) for r in store.query("SELECT id, town, village FROM parcel")}
    rec = rec[rec.LOC_ID.isin(pv.keys()) & rec.SITE_ADDR.notna()].copy()
    rec["key"] = rec.SITE_ADDR.str.upper().str.replace(r"\s+", " ", regex=True).str.strip()
    same = rec.groupby(["town_id", "key"]).LOC_ID.agg(set).to_dict()
    rec = rec.fillna("")
    towns = sorted(rec.town_id.unique())
    per = args.n // len(towns)
    rng = random.Random(args.seed)
    sample = pd.concat([rec[rec.town_id == t].sample(per, random_state=args.seed + int(t)) for t in towns])

    stats: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])  # cases, top1, top5
    town_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    times: list[float] = []
    slow: list[tuple[float, str]] = []
    amb_cache: dict[frozenset, int] = {}

    def ambiguity(want: set[str], town_id: int) -> int:
        """Parcels in the town that share the wanted parcels' number and street (what any list must choose from)."""
        key = frozenset(want)
        if key not in amb_cache:
            marks = ",".join("?" * len(want))
            pairs = store.query(f"SELECT DISTINCT number, street_key FROM address WHERE parcel_id IN ({marks})",
                                sorted(want))  # fmt: skip
            ids = set(want)
            for p in pairs:
                ids |= {r[0] for r in store.query(
                    "SELECT a.parcel_id FROM address a JOIN parcel p ON p.id = a.parcel_id "
                    "WHERE a.street_key = ? AND a.number IS ? AND p.town_id = ?", (p[1], p[0], town_id))}  # fmt: skip
            amb_cache[key] = len(ids)
        return amb_cache[key]

    misses: dict[str, list] = defaultdict(list)
    for r in sample.to_dict("records"):
        r["town"], r["village"] = pv[r["LOC_ID"]]
        want = same[(r["town_id"], r["key"])]
        for kind, text in rewrites(r, rng):
            if args.only and kind != args.only:
                continue
            t0 = time.perf_counter()
            got = store.suggest(text, limit=8)
            times.append((time.perf_counter() - t0) * 1000)
            slow.append((times[-1], text))
            ids = [g.id for g in got]
            top1, top5 = bool(ids[:1] and ids[0] in want), any(i in want for i in ids[:5])
            group = "exact" if kind in EXACT else kind
            if ambiguity(want, r["town_id"]) > 5:
                group = "ambiguous: >5 parcels share number and street"
            for key in ((kind,) if group.startswith("ambiguous") else (kind,)) + (f"[{group}]",):
                s = stats[key]
                s[0], s[1], s[2] = s[0] + 1, s[1] + top1, s[2] + top5
            ts = town_stats[f"{r['town']} [{group}]"]
            ts[0], ts[1], ts[2] = ts[0] + 1, ts[1] + top1, ts[2] + top5
            if not top5 and not group.startswith("ambiguous"):
                misses[kind].append((text, r["SITE_ADDR"], r["town"], [(g.address, g.town, g.match) for g in got[:3]]))

    def table(d: dict[str, list[int]], title_: str) -> None:
        print(f"\n{title_:<38} {'cases':>6} {'top1':>7} {'top5':>7}")
        for k in sorted(d):
            n, a, b = d[k]
            print(f"{k:<38} {n:>6} {100 * a / n:>6.1f}% {100 * b / n:>6.1f}%")

    print(f"seed {args.seed}: {len(sample)} sampled addresses ({per} per town), {sum(v[0] for k, v in stats.items() if k.startswith('['))} queries")  # noqa: E501
    table({k: v for k, v in stats.items() if not k.startswith("[")}, "rewrite")
    table({k: v for k, v in stats.items() if k.startswith("[")}, "group")
    table(dict(town_stats), "town [group]")
    q = statistics.quantiles(times, n=100)
    print(f"\nlatency ms: p50 {q[49]:.2f}  p90 {q[89]:.2f}  p99 {q[98]:.2f}  max {max(times):.2f}")
    print("slowest:", [(round(t, 1), x) for t, x in sorted(slow, reverse=True)[:5]])
    if args.show_misses:
        for kind, ms in sorted(misses.items()):
            print(f"\n-- misses {kind} ({len(ms)})")
            for m in ms[: args.show_misses]:
                print("  ", m)
    if args.json:
        args.json.write_text(json.dumps({"seed": args.seed, "stats": stats, "towns": town_stats,
                                         "latency_ms": {"p50": q[49], "p90": q[89], "p99": q[98], "max": max(times)}},
                                        indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
