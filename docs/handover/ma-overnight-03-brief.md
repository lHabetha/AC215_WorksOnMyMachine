# Overnight Massachusetts agent, part 3: the full brief

The `/goal` prompt ([`ma-overnight-02-goal.md`](ma-overnight-02-goal.md)) is the short version, because `/goal` takes
at most 4,000 characters. This file has the details behind it. Read part 1,
[`ma-overnight-01-setup.md`](ma-overnight-01-setup.md), first and do its setup steps 1 to 3. Its rules hold for
everything below.

## 1. The product

Build a tool for town tax assessors in Massachusetts. Owners add pools, extend decks and porches, build garages and
sheds, and add living space, and the assessor often finds out years later or never. Your tool finds those changes by
comparing MassGIS aerial photos of the same property across flights: the newest flight (2025) against the one before
it (2023, about two years earlier).

It uses MassGIS data only: aerial photos, parcels with assessor values, and any other MassGIS layer that helps. It does
not need the AlphaEarth embeddings or the existing search index.

Changes that matter, as far as Linus knows: a new pool, a bigger deck or veranda or porch, a new garage or outbuilding,
an addition that grows the building footprint or the living area, and a new house on an empty lot. If you find other
visible changes that change assessed value, include them. Most properties will show no change, and the tool must say
that plainly.

## 2. Stage 1: one address (the must-have for tonight)

A user types an address. The tool finds the property and shows:

- the property in the newest flight and in the flight before it, aligned so the change is easy to see, with the
  parcel boundary;
- a very short plain-language summary, a sentence or two, of what changed in a way that could change the tax
  assessment, with a rough size where it can be measured. Examples: "Built an in-ground pool, about 450 sq ft." or
  "The house footprint grew by about 300 sq ft on the north side." or "No visible change.";
- how sure the tool is.

Comparing against what the assessor already records (for example a pool already counted in `OTHER_VAL`) could help an
assessor a lot. Decide yourself whether it belongs in stage 1.

The address search must work however people write addresses ("Main St", "Main Street", with or without the village
name). Part 1 section 4 describes the gap the existing lookup has.

## 3. Stage 2: changes across an area

A user asks for changes in an area instead of at one address, for example "properties in Hyannis that built a pool
since the last flight" or "biggest additions in Barnstable". The tool answers fast with a ranked list of properties
(addresses, not owner names), each with its before and after photos and its summary, on a map. Show uncertain hits
ranked lower and marked as such instead of hiding them.

Scope: the town of Barnstable first. All of Cape Cod (Barnstable County, 15 towns) if you get there.

Do stage 2 after stage 1 works on dev. If stage 1 and stage 2 work for Barnstable, extend to all of Cape Cod.

## 4. How you find the solution

Linus deliberately gives no method. Find the best one yourself. Some directions people would consider: classic
change detection on the photos, building outlines and parcel geometry to narrow the search, segmentation or detection
models (pretrained, fine-tuned, or trained on labels you make), and vision LLMs (Haiku, Sonnet) judging image pairs.
Combinations are possible. These are examples, and none is preferred.

What Linus does ask:

- **Try several genuinely different approaches** and choose by hard numbers, not by taste. Measure on the same
  evaluation set: precision and recall per change type, how often "no change" is right, error of the size estimate,
  time per address, cost per property, and the projected time and cost for all of Barnstable and all of Cape Cod.
- **Build the evaluation set yourself**, from real Barnstable parcels you label by looking at the image pairs, with
  enough real changes of each type to make the numbers mean something. Keep it in the repo (coordinates or parcel ids
  and labels, no owner names) so later work can rerun it.
- **Record the comparison** in one table in the repo (approach, numbers, cost, verdict), with the evaluation set
  described, and put the main choice in `docs/decisions.md` as a new D entry.
- Look at the actual images while you work. Spring flights have no leaves, pools may be under winter covers, and
  shadows, camera angle and the two flights' slightly different alignment will cause false changes. Your numbers
  should show how you handle those.

## 5. Where it lives and how it looks

- **Its own mode on dev.earthgrep.com.** The user switches into it and the whole interface changes to fit this job;
  it is more than an agent in the chat picker. It can use the existing accounts, API, deploy and code where that
  helps, and it can look very different from the search chat. It does not have to be a chat or a single agent at all.
- **The UI quality bar is high.** Minimal, polished and usable, like a product from a well-funded startup. Few words on
  screen, no clutter, no generic AI look. Use the best UI skills and design guidance you have. Linus suggests Fable 5.2
  subagents for UI work; use them if they give a better result. It must work at desktop and phone widths. Keep the
  Earthgrep feel: background `#192129`, green `#34F56D` for titles and the logo, white text, one font.
- Show the attribution "MassGIS (Bureau of Geographic Information), Commonwealth of Massachusetts" wherever photos or
  parcels are shown.
- Check your UI yourself in a real browser on dev (screenshots you look at, both widths) before you call it done.

## 6. Rules in short

Part 1 section 1 has the full list. Most important: never delete anything in S3; never print secrets; no owner names
anywhere; no untargeted `pulumi up` and keep Linus's local `Pulumi.prod.yaml` change out of every Pulumi run; squash
merges to `main` (which deploys dev by itself) after `make ci-local`; no release to app.earthgrep.com; no hardcoded
searches; keep `main` green for the MS4 cut on Mon 1 Dec, 10 PM ET; times in Boston ET. Temporary extra compute for a
day or two is allowed inside the AWS quotas and budget; tag it and say what it cost.

## 7. Done, and the morning report

Done for tonight means: stage 1 is merged to `main`, live on dev, and tested there by you on a set of real Barnstable
addresses (with changes and without). Then stage 2, then all of Cape Cod, as far as the night goes. Do not stop at a
plan or a prototype on the laptop.

Keep a running log as you work, and finish with a morning report for Linus in the repo
(`docs/handover/ma-overnight-report.md`, merged through a PR). Keep it short and in plain English:

1. Anything Linus must do, at the top. Ideally nothing.
2. What is live on dev, and how to try it: the URL, how to switch into the mode, three addresses to try.
3. The approaches you tried and the numbers table, and why you chose the winner.
4. Cost of the night (AWS and Anthropic, rough), and every box you started with its state.
5. What is not done yet and what you would do next.
6. How you kept the AWS login alive, and whether it needs Linus next time.

Times in the report are Boston ET.
