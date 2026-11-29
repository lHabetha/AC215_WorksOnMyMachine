Build a tool for Massachusetts town tax assessors that finds property changes that raise assessed value, from MassGIS aerial photos only. It compares the newest flight (2025) with the one before it (2023). Changes that matter: a new pool, a bigger deck, veranda or porch, a new garage or outbuilding, an addition (more footprint or living area), a new house on an empty lot, and anything else visible that changes value. Most properties show no change, and the tool must say so plainly. No AlphaEarth embeddings are needed.

Read these first, in the repo at docs/handover/:
- ma-overnight-01-setup.md: context, the data, the rules, and 3 setup steps. Do them before anything else: (1) AWS login (I help once, then you log in again yourself), (2) the Anthropic key from Secrets Manager, without printing it, (3) live state checks.
- ma-overnight-03-brief.md: the full brief behind this prompt (details, UI bar, evaluation, morning report).

Stage 1 (must work tonight): type any address, however it is written ("Main St" or "Main Street"). See the parcel in both flights, aligned, with its boundary, plus a 1 to 2 sentence plain summary of what changed with a rough size ("Built an in-ground pool, about 450 sq ft." or "No visible change.") and how sure the tool is.

Stage 2: area questions such as "properties in Hyannis that built a pool". The answer is a ranked list with addresses, before and after photos and summaries, on a map. Rank uncertain hits lower and mark them; never hide them.

Scope: the town of Barnstable first, then all of Cape Cod (15 towns) if time allows.

Method: open. I give none on purpose. Try several genuinely different approaches. Measure them on an evaluation set you label yourself from real Barnstable parcels (keep it in the repo). Pick the winner by hard numbers: precision and recall per change type, size error, time per address, and cost per property and for all of Cape Cod. Record the table and a new D entry in docs/decisions.md.

UI: its own mode on dev.earthgrep.com that changes the whole interface. Minimal, polished, startup quality, few words, no AI slop, works on desktop and phone. Use the best UI skills you have (Fable 5.2 subagents if they help). Keep the Earthgrep colours. Check it yourself in a real browser on dev.

Rules (full list in file 01):
- You have blanket approval for in-scope work: PRs, squash merges to main (dev deploys itself), search box deploys, test accounts on dev.
- Temporary bigger VMs or GPU boxes for a day or two are fine within quotas. Tag them and report the cost.
- NEVER delete anything in S3.
- Never print secrets. No owner names anywhere.
- No untargeted pulumi up, and keep my local Pulumi.prod.yaml change out of it.
- No release to app.earthgrep.com.
- No hardcoded searches.
- Keep main green (MS4 cut Mon 1 Dec, 10 PM ET).
- Times in Boston ET.
- Don't ask me for anything unless you are fully blocked.

Done: stage 1 merged, live on dev and tested there by you on real addresses. Then stage 2, then Cape Cod. End with docs/handover/ma-overnight-report.md (see file 03, section 7).
