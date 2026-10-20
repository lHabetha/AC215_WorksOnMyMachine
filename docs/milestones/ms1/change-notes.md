# MS1 proposal: change notes (v0 to v2)

Why the MS1 proposal changed from the team draft to the current version, for teammates and their coding agents. v0 = the team draft as committed in 0dc6be8; v1 = 632349e; v2 = 60947c6 (current `docs/milestones/ms1/proposal.html`, built to `Earthgrep-MS1-Proposal.pdf`). "Brief item N" refers to Luca's revision instructions, which are summarised in each row. "Review:N" refers to lines of `docs/milestones/ms1/review-and-alternatives.md`.

Sources used below:
- Guidelines = `CourseMaterials/AC 215 Project Guidelines.pdf` (section number given)
- MS1 page = `CourseMaterials/Milestone 1 _ AC215.pdf`
- Review = `docs/milestones/ms1/review-and-alternatives.md` (line numbers)
- Feas = `docs/feasibility.md`, Context = `docs/CONTEXT.md`

> Note (9 Oct 2026): the PDF submitted on Canvas is `Earthgrep-MS1-Submitted.pdf`. It was edited after v2 and differs from `proposal.html`: 320 m / 80 m layers, an LLM seed check, MCP in core scope, precision@k ≥ 0.8 targets. The submitted PDF is the scope reference (`docs/decisions.md` D8).

## Still open (the team must fill in or confirm)

| Item | Where in the PDF | Status |
|---|---|---|
| Nic Bohm's email | authors line, yellow `EMAIL` | unknown |
| Primary user (NGO / research / newsroom analyst building a US-wide inventory) | section 1, pale yellow | proposed by Luca, confirm |
| Three states CA, TX, AZ | section 3 "In scope", pale yellow | tentative, confirm |
| Concept list (solar farms, airports, mines as "first candidates"; 3–5 in total) | section 3 "Success" | not fixed yet |
| FAA and MSHA as truth sources | sections 1, 2, 3 | written as candidates, never used yet |
| Scan-time estimates (320 m est. 0.3–2 s, 80 m est. 4–30 s in RAM) | sections 2 and 5 | no measurement; replace after a VM run |
| "All US ×1.26" in the size table | section 2 | the audit found no record for 1,937 tiles / ×1.26 and estimates ×1.19–1.21 (Review:111). Kept as is; the 1,937 figure was dropped |
| Index resolution 320/80 m vs 300/100 m in our other docs | throughout | unchanged from v0 (Review:119, 198) |

## Changes

| What changed | Why | Evidence |
|---|---|---|
| Authors: Linus, Anthony (acs@g.harvard.edu), Luca, Nic Bohm, Alvin Ekelund with emails; only Nic's email is a placeholder | MS1 page asks for all names with emails | Luca |
| Gap rewritten: Earth Index open since 28 Apr 2026, LGND text search in CARTO since May 2026; the gap is now "no per-concept precision for a region, no published country-scale precision/recall against registries" | v0 said Earth Index is closed and nobody offers text search; both false. Guidelines 1: compare closest solutions and name the gap | Review:29-34; earthgenome.org and carto.com posts (verified by fetching the page on 29 Sep 2026) |
| Airport result plus Zhang et al. 2026 used as the reason calibration matters | shows the gap with our own data | Feas:114; arXiv:2609.29151 (verified by fetching the page on 29 Sep 2026) |
| One primary user added; registered concepts are for measuring, unregistered ones (greenhouses, sand and gravel pits) are the payoff | Guidelines 1 and 5: specific user and unmet need | Review:36-41 |
| Problem statement now asks for a measured precision per concept and region | follows the new gap | brief item 2 |
| Design: prototype baseline, linear probe with same-region hard negatives as main model, LLM planner kept for the interface, LLM seed check and vision verifier only if they beat the probe on held-out regions; six-step loop moved to an "optional agent mode" | Guidelines 3: start with a baseline, justify every agent or tool. Our measured failures are embedding-level | Review:43-48; Feas:92-93, 114-116 |
| Goal B shortened: interviews after MS3; market signal kept in one sentence | lighter text | brief item 3 |
| Scope: 3 states for development and evaluation, one CONUS run as scaling test; MCP and change queries are stretch | Guidelines 5 (overly ambitious scope); Context planned 2–3 states for MS2 | Review:71-76; Context:277 |
| Success metrics: precision@k and recall for 3–5 concepts on buffered held-out regions against registries; probe must beat the prototype (0.56 OSM-matched p@100 for airports); coarse query in seconds. Removed "p@100 ≥ 0.8", "< 10 s verified", Sentinel-2 k-NN baseline and "validated with outside users" | v0 targets were not tied to any measurement | Review:57-62 |
| Minimum components: claim only large/heterogeneous data and scalability; say what we train (probes, verifier if kept) and what we use (AEF, Gemini) | Guidelines 4: say what you built vs used; v0 over-claimed complex models and expensive inference | Review:78-83 |
| Evaluation validity bullet in risks (OSM seeds vs registry truth, verifier rejects kept out of test sets, no LLM-checked labels to judge the LLM, buffered held-out states) | the planned ablation result is only meaningful with these | Review:64-69, 137 |
| Ethics expanded: who benefits, who could be harmed (wrongly flagged operators, sensitive infrastructure), mitigations, ODbL share-alike | Guidelines 1: benefits, harms, mitigations | Review:91 |
| Milestones rewritten to match the smaller scope (MS2 ingest 3 states + CONUS coarse layer, probe vs prototype; MS3 API, index VM, Vertex/W&B pipeline, held-out evaluation; MS4 frontend, planner, LLM ablations, CONUS run, interviews; MS5 GKE, CI/CD, demo, blog; stretch MCP, change queries) | consistency with the new scope | brief item 10 |
| Wireframe: "Agent plan" to "Query plan"; query text without "since 2020"; region "Texas · 2024"; verifier "off"; results panel shows "est. precision@100 for this concept in TX: 0.xx" (placeholder) instead of "vs EIA: 41/47" | matches the calibrated-search design; change queries are stretch | brief item 12 |
| Flow figure: planner output "concept, region, years"; "OSM / registries"; seed check and verifier dashed and labelled "ablation"; loop labelled "optional agent mode"; results "map · API" | same | brief item 4 |
| Data table: registries row added (USPVDB v4.0 with DOI, EIA-860 as ≥ 1 MW with plant-level coordinates, FAA/MSHA as candidates); OSM role reduced to seeds, labels and a secondary check | USPVDB is the better solar truth; v0 said EIA covers "every US generator" | Review:92, 115; audit.md:29 |
| Size table cut to 10, 20, 80, 320 m; cost table cut to 320 m, 80 m and plan | lighter; brief item 13 | brief |
| References: [5] Earth Index now the 2026 open-access post; added LGND/CARTO 2026, Zhang et al. 2026, USPVDB v4.0; renumbered 1–17 in order of first citation | brief item 11 | |
| Style: fewer bold phrases, no arrows or em-dashes in prose, 5 "measured" pills instead of 11, a little more line and paragraph spacing; removed "a representation, not an instrument", "grep, but over the ground" and "unlocks" | Luca's feedback: too dense, reads as AI-written; Guidelines 5 | Review:94 |

## Number fixes

| v0 | v1 | Evidence |
|---|---|---|
| "10 unseeded solar farms, hundreds of km away" | 6–91 km from the nearest seed; solar precision@30 = 12/30 by eye | Review:102, 132 (checked against the test-5 report) |
| "OSM-verified precision" | "OSM-matched" (object within 3 km of any mapped aerodrome, incl. small strips) | Review:114 |
| Google bucket "provider pays" | requester pays; same-region VM reads avoid egress | Feas:11; Review:103 |
| "16,009 US aerodromes" | 16,009 aerodromes in the CONUS bounding box | Feas:106; Review:104 |
| 1,343,483,498 cells "incl. coastal/inland water" | all cells in tiles touching CONUS, incl. parts of Canada and Mexico | Review:105 |
| 10 m window "12–31 s" | 12–20 s | Feas:13; Review:107 |
| "measured ≈ 320 M cells/s", "measured ≈ 2.75 GB per tile" | both pills removed; 2.75 GB and 4.2 TB/yr sentence dropped; scan times now "est." ranges (low end from the 320 M figure, high end from Context:135's 45–180 M cells/s) | Review:109-110 |
| 80 m "15–60 s from disk" | "minutes from disk" | Review:112 |
| "80 m blurs sites under ~5 ha" vs "≥ ~0.5 ha" | "small sites blur at 80 m and are refined at 10 m", no number | Review:113 |
| EIA-860 "every US generator" | generators ≥ 1 MW, plant-level coordinates | Review:115 |
| all-US 20 m ≈ 1.8 TB | ≈ 1.7 TB | Review:116 |
| "Gemini or Claude", "Sonnet-class" cost | Gemini on Vertex AI (course credits); $0.02–0.06 per query marked as a rough estimate; "< $0.50 vision budget" dropped | Review:121 |
| "This already works" | "Early evidence" | Review:89 |
| CONUS query "64 min" | "64–70 min" (both values are in our records) | Review:106 |
| "~100 GB per CONUS query", Geofabrik "≈ 10 GB" | dropped (decoded bytes; size still [verify] in our docs) | Review:108, 117 |

# v1 to v2

v2 = `docs/milestones/ms1/proposal.html` after the "simplify and sparsify, make it human looking" request, built to `Earthgrep-MS1-Proposal.pdf` (3 pages, the third about 60% full). All v1 decisions above are kept; no number changed value, some were dropped.

Word counts (v1 to v2):
- pdftotext, whole PDF: 2,836 to 1,946 (-31%)
- pdftotext, everything before References: 2,587 to 1,758 (-32%)
- HTML prose only (no tables, figures or references): 1,901 to 1,345 (-29%); v2 includes about 90 new words for the success targets

## Cuts

| What | Now |
|---|---|
| AEF size table (10/20/80/320 m, all US, x9 years) and its note | one sentence: CONUS is about 86 GB per year at 80 m and 5.5 TB at 10 m (int8) |
| "Query speed and seeds" column (per-tile times, parallel readers, 0.2 s dot product, 16,009 aerodromes) | one sentence: 64-70 min per CONUS query on a laptop, 12-20 s for a small 10 m window |
| Cost table (320 m / 80 m / plan rows, VM types, GCS prices) | one paragraph: coarse to fine (320 m RAM, 80 m disk, 10 m on demand), ~$60-160/month, ≈ $300-700 per semester within credits, HTTPS mirror free, Google bucket requester pays, Gemini est. $0.02-0.06/query, all unmeasured |
| Evidence table "one click vs prototype" row; cell counts; airport "19 + 2 borderline by eye" | solar and airport rows only, shorter |
| Background: sensor list, Clay/LGND detail, Google tutorial and open-source demo, palm-oil example, "LLM agents that use tools" reading | 2 short paragraphs + primary user |
| Data table: requester-pays note (moved to cost), 8192² tiles, global 465 TB, EIA-860M, Planetary Computer, first operating year | shorter rows |
| Data quality: 6 numbered items in one paragraph | 5 short bullets |
| Goal A/B, scope, minimum components, learning emphasis, architecture, risks, ethics | shorter; same content |
| "measured" pills: 5 | 2 (header legend + evidence table) |
| References: 17 | 12, renumbered by first citation. Dropped: Google BigQuery tutorial, yagays demo, Seeding the search (palm oil), GeoLLM-Engine/GIS Copilot, AEF in CARTO |

## Additions and fixes

| What | Why |
|---|---|
| Example success targets (labelled "targets, not results"): solar p@100 ≥ 0.7 vs USPVDB on a held-out state; probe beats prototype on p@100 for every concept; coarse 320 m CONUS query under 5 s; each LLM step kept only with ≥ +0.05 p@100 over the probe | Luca asked for numeric success criteria; numbers from Luca's brief, checked against the doc (12/30 solar, 0.56 airports, est. 0.3-2 s scan) |
| "AEF is annual and lags 3-15 months" to "AEF is annual (one layer per year)" | lag was unverified |
| "illegal mines and airstrips" found with Earth Index: dropped; ethics example no longer says "illegal mining" | the Earth Index post mentions airstrips (Peru) and quarries (Balkans), not illegal mines |
| MS5 project column: "Final held-out evaluation report per concept; model and data versions frozen"; stretch items moved to a note under the table | MS5 needed a real project item |
| Section 5 heading shortened to "Expected cost"; US-central1 / list-price qualifier moved into the text | lighter |
| Style: "we" voice, fewer parentheses, no "·" separators in prose, milestone dates as "MS2, 20 Oct", less bold, larger body font (9 pt) and more spacing | Luca's feedback: sparser, more human |

## Still open

Unchanged from v1: Nic Bohm's email, primary user, CA/TX/AZ, concept list, FAA/MSHA as candidates. New: the four success targets are proposals from Luca and need team sign-off.
