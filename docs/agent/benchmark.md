# The agent benchmark, in short

`scripts/bench.py` sends a fixed set of search requests to a deployed Earthgrep agent (e.g. `luka.earthgrep.com`),
waits for each answer, and scores the places the agent put on the map against OpenStreetMap (OSM). Each request is its
own chat with one message. Because the agent is not deterministic, every request is repeated (`--repeat`, 2 or 3).
Results land in `bench-runs/<date>-<build>-<label>/` (`run.json` = totals, `results.jsonl` = one row per request and
repeat) and in W&B (`earthgrep/earthgrep-bench`). Every run is logged in `docs/agent/experiment-log.md`.

## The prompts

The 20 queries live in `scripts/bench_queries.py`. Each one is a plain request plus the OSM objects that count as the
right answer ("truth"), frozen in `scripts/truth/` so every run is scored against the same list.

| name | prompt sent to the agent | OSM truth tag(s) | min. size for recall | match distance |
|---|---|---|---|---|
| golf_ma | golf courses in Massachusetts | leisure=golf_course | 5 ha | 150 m |
| golf_fr_idf | golf courses in Île-de-France | leisure=golf_course | 5 ha | 150 m |
| solar_ma | solar farms in Massachusetts | power=plant + plant:source=solar | 1 ha | 150 m |
| solar_tx | solar farms in Texas | same | 1 ha | 150 m |
| solar_es_ext | solar farms in Extremadura, Spain | same | 5 ha | 150 m |
| airports_co | airports in Colorado | aeroway=aerodrome | 10 ha | 150 m |
| airports_fr_bre | airports in Brittany, France | aeroway=aerodrome | 10 ha | 150 m |
| camp_vt | campgrounds in Vermont | tourism=camp_site | none | 300 m |
| camp_fr_cvl | campgrounds in Centre-Val de Loire, France | tourism=camp_site | none | 300 m |
| quarry_vt | quarries in Vermont | landuse=quarry | 1 ha | 150 m |
| quarry_es_gal | quarries in Galicia, Spain | landuse=quarry | 1 ha | 150 m |
| nuclear_fr | nuclear power plants in France | power=plant + plant:source=nuclear | none | 150 m |
| military_nv | military bases in Nevada | landuse=military, military=base/airfield/range/… | 10 ha | 150 m |
| military_fr_ges | military sites in Grand Est, France | same | 10 ha | 150 m |
| cemetery_ri | cemeteries in Rhode Island | landuse=cemetery | 0.5 ha | 150 m |
| landfill_oh | landfills in Ohio | landuse=landfill | 2 ha | 150 m |
| marina_ma | marinas in Massachusetts | leisure=marina | none | 300 m |
| prison_tx | prisons in Texas | amenity=prison | 2 ha | 150 m |
| wastewater_nj | wastewater treatment plants in New Jersey | man_made=wastewater_plant | 0.5 ha | 150 m |
| datacenter_va | data centers in Virginia | building=data_center or telecom=data_center | 0.2 ha | 150 m |

The mix is deliberate: US and European regions, easy cases (golf), known weak cases (solar in Texas, airports,
campgrounds, quarries, military) and one high-security case (French nuclear plants, whose aerial imagery is censored).

Two subsets are used to save money:

- **CORE** (`--core`, 8 queries): golf_ma, solar_ma, airports_co, camp_vt, quarry_vt, nuclear_fr, military_nv,
  wastewater_nj.
- **SEED** (8 queries, where the "can't find good examples" problem lives): golf_ma (regression guard), solar_tx,
  airports_co, quarry_vt, nuclear_fr, military_nv, military_fr_ges, prison_tx.

"Min. size" means smaller OSM objects still count as correct when shown, but are not counted as missed for recall.
"Match distance" is how far a shown place may be from an OSM outline and still count as a hit.

## The columns

Per row (one request, one repeat):

| column | meaning |
|---|---|
| pass | The run behaved: the job finished, gave exactly one final answer of kind "results", showed at least 1 place, and broke none of the guardrail rules (`v2/evals/rules.py`). Says nothing about whether the places are right. |
| failures | Which rules failed, if any. |
| seconds, cost_usd | Wall time and Anthropic API spend for that request. |
| tools | The tool calls the agent made, in order. |
| shown | Places on the map in the final answer (examples the agent started from are not counted). |
| hits | Shown places that land on (or within the match distance of) any truth object. |
| **precision (P)** | hits / shown. "Of what it showed, how much is real?" |
| held_out | Truth objects left after removing the agent's own examples and the too-small ones. |
| **recall (R)** | Distinct held-out objects hit / held_out. "Of what exists, how much did it find?" |
| **recall_ceiling (R-ceil)** | shown / held_out, capped at 1. The best recall possible given how many places were shown (the agent shows at most 100, so e.g. golf_ma's 340 courses cap recall at about 0.24). Read R next to it. |
| yes_shown, yes_hits, **precision_yes (P-yes)** | Same as precision, but only over places the image checker (Haiku) labelled yes. Tells you if the checker is right when it says yes. |
| examples, examples_accepted | Seed examples the agent looked at (from OSM / Wikidata) and how many passed the image check. Few accepted = weak starting point. |
| rounds | Search rounds the agent ran. |
| unresolved, unmatched | Bookkeeping: shown ids with no coordinates; shown places that hit nothing (for spot checks by hand). |

Summary numbers (in `run.json`, the experiment log and W&B):

- **Macro P / R / R-ceil / P-yes**: average per query over its repeats, then average over queries. Queries that showed
  nothing are skipped (precision is undefined there).
- **min/prompt, $/prompt**: average time and cost per request.
- `bench.py compare <run A> <run B>` puts two runs side by side per query: pass rate, median seconds, median $, and
  mean P, R, Rc for A and B. A `~` means the change is smaller than the spread between repeats, i.e. probably noise
  (about 0.1 for most queries, 0.3–0.5 for military and landfill).
