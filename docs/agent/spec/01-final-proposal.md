
# Search agent: final build proposal
Revised on 29 Oct from your comments, for a last review before you say go. Nothing is built yet. Where this tab and the older tabs differ, this tab wins.
## How a search works
Every search is one loop:
- 
Scope. The agent sets where to search and at 40 m or 320 m, always for 2025. Code checks whether the search is possible. Any area that isn't a whole country or state gets a polygon.
- 
Examples. The agent collects example places (OSM first, then Wikidata, then the web), and Haiku checks them on satellite images.
- 
Search. Code averages the good examples into one direction and finds the most similar places: the top 100 by default, 500 at most.
- 
Check. Haiku looks at an image of every result and scores it from −1 to +1.
- 
Refine or show. If the results look wrong, the agent refines: a logistic regression (LR) is trained on the search box from the scores, searches, and is deleted. Otherwise the agent shows the results.
- 
Final message. It names the scope and resolution, and says what changed or why it can't answer.
The model does what needs language or eyes. Code does what needs numbers.
## Chats, searches and labels
- 
A chat holds a list of searches, one per thing the user asked for. The last one worked on is the active one.
- 
Each search owns its scope, its rounds (up to 500 results each) and its labels (Haiku's scores and the user's marks).
- 
No label sharing between searches for now. A search only reads its own labels. Sharing, and reusing seeds from earlier searches, come later.
- 
The model sees only one line per search, e.g. "s1 Golf courses in MA · round 2 · 94 shown · 40 m · 2025". The details stay in Postgres, and tools read them by search id.
- 
Every user message starts a fresh model conversation: earlier messages as text, plus that list of searches.
Which search a message belongs to:
- 
No search yet: a new search.
- 
The user clicked a search or a result: that one.
- 
The message clearly refers to a search ("try again"): that one.
- 
Nothing matches and it reads as a new request: a new search.
- 
Unsure: ask the user.
A follow-up that clearly refers to an earlier search keeps that search's year and region, unless the user says otherwise.
## The tools
 | 
Tool | 
What it does
 | 
set_scope | 
Opens or changes a search: region, 40 or 320 m, expected results. Says whether the search is possible, and if not, why
 | 
set_polygon | 
Builds any area that isn't a whole index region (county, city, national parks, near the coast) and makes it the search's mask
 | 
find_examples | 
Adds example places from OSM, Wikidata or the web, and has Haiku check them
 | 
search | 
Runs one round: initial (average of the examples) or refine (LR)
 | 
check | 
Haiku scores places from −1 to +1
 | 
show | 
Sends a round's results to the app, with a filter
 | 
find_feedback | 
On a follow-up: returns everything done so far, then makes the agent write a diagnosis before anything changes
 | 
web search and fetch | 
Anthropic's tools, used freely
Each tool has its own markdown doc, and every prompt is a file. They are used in the first version as they are and stay marked DRAFT, because they may still change a lot. You don't need to review them now. Every tool result ends with a status, a one-sentence next hint and the remaining budget.
set_scope
- 
The year is always 2025. If the user asks for another year, the search runs on 2025, the results show normally, and the final message says "I can only search the newest year (2025) for now, not 2019". (You said refusing until the user agrees is fine too. I picked running it because it saves the user a round trip.)
- 
100 potential results by default, 500 at most. Only the user can raise it.
- 
The search is not possible when the place is outside our 43 countries, the scope has fewer than 16 cells, the thing can't be seen in yearly 10 m data, or the user asks about change over time. The agent then answers at once with the reason.
- 
Countries, states, the other index regions and names like "New England" work directly. For anything else, set_scope answers "needs a polygon" and next tells the agent to call set_polygon.
- 
A security slot exists (private homes, military bases) but stays empty for now.
set_polygon (new, in the first version)
- 
The agent picks how to build the area: an OSM admin boundary (county, city, district); a theme recipe per country (national parks, protected areas, military land, forests, islands, lakes); a Wikidata cross-check when OSM looks incomplete; PAD-US for US public land; combining areas (union, intersect, minus, buffer such as "within 5 km of the coast"); or, as a last resort, a list or file found on the web.
- 
The polygon is stored in the search service as a mask. Searches then only scan cells inside it, and the old limit of 60 regions per search goes away.
- 
It returns the area, the cells inside, how much of it our data covers, and an updated expected count. An ambiguous name ("Georgia") makes the agent ask.
find_examples
OSM with the best tag, then check. Not happy: other tags or Wikidata, then check. Still not happy: web search for named places, then check. The agent searches once it is happy with the examples, usually at 8 or more accepted from 3 or more areas. The tool doc says which source is best for which kind of thing.
search
- 
initial: the average of the accepted examples. Needs at least 3.
- 
refine: LR, see below. At most 3 refine rounds per message.
- 
Scan depth is set by code only, never by the user or the agent: max(0.6 % of the scope's cells, n). n is what a 0.5 s query can scan, 6 M cells for now until it is measured. Small scopes are scanned in full.
check
 | 
Label | 
Score | 
Means
 | 
sure yes | 
+1 | 
Clearly the thing
 | 
likely yes | 
+0.5 | 
Most likely; one feature is missing or hidden
 | 
unsure | 
0 | 
Can't tell
 | 
likely no | 
−0.5 | 
Most likely something else
 | 
sure no | 
−1 | 
Clearly not, and Haiku can say what it is instead
- 
Haiku sees the concept card (the thing, its features, its look-alikes) and one image with the place outlined. It does not see the name, coordinates, OSM tags or the expected count.
- 
Code caps the score when the image is too coarse. For example, a small thing on 10 m Sentinel-2 never reaches ±1.
- 
Every potential result is checked: 100 by default, or up to 500 at about 2–3 min.
- 
At the end, code reports found vs expected to the agent, with a diagnosis (on target, ranking off, a look-alike, wrong examples, more than expected, images too coarse) and a suggested next step. Refine is always offered.
- 
"Try again" can re-check with a different bias: strict, lenient, or excluding a look-alike.
- 
A running check always finishes.
show
- 
At most 250 shown. By default only "sure no" is hidden. "Show everything" shows all of them.
- 
"Only the highly correct ones" shows sure and probable matches. Where the images are too coarse for "sure", the unsure ones stay too, and the message says why.
- 
The agent leans towards keeping more results rather than fewer.
- 
JSON and CSV export of all results after every search.
find_feedback (follow-ups)
- 
It returns the search's full record (paged, never cut).
- 
The agent fills in a diagnosis: what the user wants, what is wrong, which step caused it, and what to change.
- 
Only then may the search change. A round identical to an earlier one is refused, so "try again" must change something real.
- 
The final message says what changed.
## LR: the first version
It runs on the search box, where the vectors already are. Each refine round creates a model, trains it, scans with it and deletes it. From start to finished scan it takes about 25 s in the worst case (all 43 countries) and 2–3 s for one state, inside your 30–45 s limit. We can optimize it later.
Training data (the 64 numbers of each cell, at the search's resolution, for 2025):
 | 
From | 
Cells used | 
Counts as | 
Weight
 | 
Accepted examples | 
An outline: up to 20 of its cells closest to its own average. A point: the cell under it | 
yes | 
1 per example, split over its cells
 | 
Results Haiku scored sure yes / likely yes | 
The place's best 10 cells or fewer | 
yes | 
1 / 0.5 per place, split over its cells
 | 
Results Haiku scored likely no / sure no | 
The place's best 10 cells or fewer | 
no | 
0.5 / 1 per place, split over its cells
 | 
Unsure and unchecked places | 
none | 
left out | 
none
 | 
Background | 
20,000 random cells from the scope, the same set every round, minus any within 500 m of a yes | 
no (weak) | 
together as much as all yes places
Splitting each place's weight over its cells stops one big outline from outweighing ten small places. The background lets LR run even when Haiku has found few "no" places, and the first message can ask for LR straight away.
The model. score = w·x + γ·(m·x) + b. Here x is a cell's 64 numbers and m is the initial direction (the average of the examples). Only w is held back by regularization, so with few labels LR stays close to the initial search and moves away as labels add up. The fit takes under 1 s with numpy and scipy.
Where it searches. The same scope, polygon mask and resolution as the search:
- 
Clusters are read best-first by how well their centre scores, plus always the clusters that hold the yes cells.
- 
It scans max(4 % of the scope's cells, n) cells, capped at 400 M cells (about 20 s on the search box).
- 
Every cell gets its score, cells merge into places, and the top 100 (or up to 500) places come back.
- 
Places this search already checked keep their labels, so only new places are checked.
 | 
Scope (40 m) | 
Cells scanned | 
Time, rough
 | 
Massachusetts (13 M cells) | 
6 M (n) | 
~2 s
 | 
Texas (430 M) | 
17 M | 
~3 s
 | 
Contiguous US (4.9 B) | 
195 M | 
~12 s
 | 
All 43 countries (27 B) | 
400 M (cap) | 
~25 s
At most 2 LR scans run at once on the search box, so other users' searches keep going. After the model is deleted, only its direction (65 numbers) is saved with the round, so find_feedback can explain the round and it can be repeated. The training cells are read on the box itself, so no vectors travel over the network.
## Keeping the agent on track
- 
System prompt: the default path above, plus the freedoms: ask the user, search the web, refine at any time.
- 
next hints in every tool result.
- 
Hard rules in code: nothing before set_scope; at least 3 examples before a search; no repeated identical round; follow-ups go through find_feedback; each message wraps up at 18 min and stops at 20 min or $2. No hard limit on how often the agent goes back for more examples.
- 
No forced order of tool calls.
Rough time for "golf courses in one state": first results after about 15 s, done after about 45–60 s.
## Cost tracking
- 
One Anthropic client for everything. Every API call writes a ledger row with its user, chat, message and search, plus tokens and dollars. The ledger is never deleted.
- 
The cost of each message is shown in the app.
- 
Postgres stores chats, messages, searches, rounds, results, labels, scopes, every step and the ledger.
## The app
It works like ChatGPT, with the map in the middle, at /app2 on dev first.
- 
Left: the chat list (rename, delete), with an account wheel at the bottom left.
- 
Chat: each answer has a live process panel (thinking streamed as a summary, every tool call, the checked images, cost, status words). The panel folds into one line when done. Then come the final message, export buttons and the cost.
- 
Map: only the listed places, with "probably not" faded and the scope outlined.
- 
Right: the results grouped by Haiku's label, with scores and a filter.
- 
Collapse buttons: Chats and Results each have a button that folds them to a thin rail, and a button on the rail to open them again. All panes resize by dragging.
## What changes on AWS
Everything goes to dev.earthgrep.com first. app.earthgrep.com changes only after your OK.
 | 
Where | 
Change
 | 
Search box | 
New search service: the scan rule, 500 places, best cells per place, background sample, polygon masks and the LR endpoint. Additive, so the current app keeps working. Deployed with infra/aws/search/deploy.sh
 | 
OSM database (data box) | 
Indexes for boundary, protected-area and military tags; PAD-US loaded once for US public land. The App VMs read it for set_polygon
 | 
Postgres, dev database | 
New tables for chats, steps, ledger and scopes. The app database is not touched until release
 | 
Dev stack settings | 
AGENT_HARNESS=v2, the $2 stop, 20 min job timeouts, streamed thinking, full process detail, cost shown
 | 
App image | 
The new frontend at /app2, later switched over to /app on dev
 | 
Deploys | 
infra/aws/app/deploy.sh dev at every checkpoint; deploy.sh release only after your OK
There are no new secrets, because both Anthropic keys are already stored. If the safety check blocks a deploy step, you get one tested command to paste.
## Who builds what: 11 agents
One agent writes the shared contracts first, because everything else depends on them. Then 10 agents work in parallel. I coordinate them, merge their PRs and keep the contracts.
 | 
Agent | 
Builds | 
Packages
 | 
0. Contracts (first, alone) | 
Data shapes, database migrations, API spec, tool interfaces including set_polygon and LR, fakes for testing | 
P01–P08
 | 
1. Storage and API | 
Chats in Postgres, chat endpoints, a real Stop button, job history | 
P11–P13
 | 
2. Agent core | 
Cost meter and ledger, step recorder, the loop, routing, hard rules, system prompt, a scripted test model | 
P14, P15, P27–P29, P39, P40a
 | 
3. Search service | 
Scan rule, 500 places, best cells, background sample, speed bench, polygon masks | 
P16–P21
 | 
4. LR | 
Training set, fit and scan endpoint on the search box, refine in the search tool | 
P35, refine half of P36
 | 
5. Scope and polygons | 
Region names, set_scope, set_polygon with OSM, Wikidata, PAD-US and buffers | 
P22–P24, P30, P31
 | 
6. Examples and check | 
Chip helpers, outlined chips, Wikidata lookup, Haiku checker, check, find_examples | 
P09, P25, P26, P32–P34
 | 
7. Search, show and feedback tools | 
search (initial), show, find_feedback | 
P36, P37, P38
 | 
8. Frontend | 
The new app: panes with collapse buttons, chat list, chat, process panel, results sidebar, export, phone layout, switch-over on dev | 
P41–P50
 | 
9. AWS and dev | 
Search box deploys, OSM indexes and PAD-US, dev settings, deploys at every checkpoint, the scan-speed test (E1) | 
P51, E1
 | 
10. Integration and evals | 
Laptop end-to-end test, evals, LR timing check, LR quality test (E2), check calibration (E3), docs | 
P10, P40b, P52, P53, E2, E3
## Checkpoints
Agents move together from checkpoint to checkpoint. Nobody passes one until I say so.
 | 
Checkpoint | 
Done when | 
Who waits
 | 
CP0 Contracts | 
Contracts merged and tagged | 
Everyone waits for agent 0
 | 
CP1 Pieces on fakes | 
Every agent's first PRs merged with tests. The frontend shows a full mock chat, and the search service runs its new endpoints on sample data | 
Nobody, each works alone
 | 
CP2 Laptop end to end | 
One full message runs on a laptop with the scripted model: scope with a polygon, examples, search, check, one LR refine, show and the final message in /app2. Search service changes are on the search box, and E1 has set n | 
Agent 10 needs everyone; agent 9 deploys the search service once agents 3 and 4 pass
 | 
CP3 Live on dev | 
dev.earthgrep.com runs the new agent with real Sonnet and Haiku. About 10 live prompts pass: a new search, a follow-up, try again, LR, a polygon, can't answer, another year | 
Agent 9 deploys; everyone fixes what breaks
 | 
CP4 Ready for you | 
Evals pass, LR finishes within 45 s everywhere, cost and time per message come from the ledger | 
You test on dev
At every checkpoint:
- 
Each agent sends me a short report: what is done, what is open, what it needs from others, and any contract change it wants.
- 
I run the combined tests, check that the pieces fit, and post a one-screen summary here.
- 
An agent that is blocked says so at once, instead of inventing its own interface.
Between checkpoints, pairs test each other's parts:
- 
Frontend and API: event and API shapes.
- 
Agent core and the tool agents: tool results and gates.
- 
Search service, LR and polygons: the new endpoints.
- 
AWS and everyone: deploys.
## Git
- 
main stays deployable. The new agent only runs where AGENT_HARNESS=v2 is set (dev), the new app lives at /app2, and search service changes are additive.
- 
One worktree per agent, on short branches like v2/lr/fit. Each PR to main stays under 500 lines with its tests and is rebased on main before review. Agents open draft PRs early, so the others see what is coming.
- 
I squash-merge after CI passes, or after local make check and make test while the CI minutes are used up (until 1 Nov).
- 
Contracts change only through a contract PR that I merge. Agents ask for changes in their reports. Migration numbers come from me, and an applied migration is never edited.
- 
Each checkpoint is a git tag on main (v2-cp0 to v2-cp4). A waiting agent starts from that tag, and dev always runs a tagged commit, so we know what is deployed.
## What I need from you
- 
A last review of this proposal, then "go".
- 
Possibly one paste command for an AWS step, if the safety check blocks it.
- 
At CP4: test on dev, and say when it may go to app.earthgrep.com.
- 
One open question: for a show-only follow-up ("show all of them"), should find_feedback run first (about 5 s more)? [yes, as in your design]
