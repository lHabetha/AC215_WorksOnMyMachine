
## 20 Oct 2026, MS2 deck
- Luca reworked the "what it is" slide: steps on the left, bullets on the right, plain-language flow (LLM finds examples, averaged, top 100 returned, Haiku checks). Lesson: on an overview slide, order the bullets as the pipeline runs and drop meta-claims ("no foundation model is trained") in favour of what happens to a query.
- Avoid repo jargon ("merged into sites") on slides; say it in plain words and keep the term for Q&A.
- `conda run -n claude python - <<EOF` does not receive the heredoc; write the script to a file or use sed/Edit.

## 9 Nov 2026, baseline crash
- A long run writes every result to disk the moment it exists (append to results.jsonl, run.json before the first
  prompt) and can be resumed. The first baseline kept 45 rows ($11) in memory and lost them to one exception.
- A poll loop never indexes a response body without checking its shape; a 500 (Redis restarting) is a transient
  outage to wait out, with a cap, not a crash. Transport errors (connection refused) count the same way.
- No helper `.py` files in a directory Python runs from: `~/inspect.py` on the VM shadowed the stdlib `inspect`
  module and broke every `python` there. Scratch scripts go under /tmp/<dir>, run with `python -I`.
- `aws login` on a Mac with several Google accounts: the console must be open in the same browser window first
  (team portal, Continue with Google); a stale session from another Identity Center instance gives 400s until the
  AWS site data is cleared (`chrome://settings/content/all`, search aws).
- The lab's Redis has no maxmemory and a tool cache of 60k strings (4 GB) with no eviction; the kernel kills it at
  ~4 GB on the 8 GB VM. Check `info memory` before a long run.

## 10 Nov 2026, seed runs
- `bench.py run` defaults to the live prompt set: a `--only` name from `bench_queries` matches nothing without
  `--prompts bench_queries`, and the run quietly writes an empty directory. Always pass the prompt module.
- `pytest ... | tail` hides the exit code; a failing test was committed that way. Run pytest alone or `set -o pipefail`.
- Multi-line python inside an SSM command's quotes is joined into one line. Base64-encode the `.py`, decode on the VM
  and run it with `python3 -I`.
- The scorer counts the last `show` event only, examples never: an agent that auto-shows a late refine round whose
  results Haiku all rejected scores shown = 0 even when an earlier round had 50 good places (military_nv, prison_tx).
- Before a $15 run that rests on an assumption about the agent ("All x in y" returns 500), spend $0.14 on one row and
  read its scope event. The assumption was wrong: the agent kept 100 and offered to raise it.
- A change that targets the hard cases must be checked on the easy ones with the same care: size-ranked OSM examples
  raised acceptance on military concepts and cost 0.07–0.22 precision on solar and data centres, because it made the
  examples deterministic and all of one size. Diversity of a random sample is a feature; measure before replacing it.
- One combined run (E1+E2+E3) saved money but hid which change hurt; the $2 bisect was needed anyway. Budget the
  bisect from the start when changes are bundled.
- "The agent showed a bad round" was a guess from the scores. Reading the events per row showed two `show` events
  for one `show` tool call: `finalize()` replaced the agent's chosen round (31 of 69 rows). Before blaming the model,
  diff what the tools were asked to do against what the events say happened.
- `git add -A docs` swept two untracked local files (a 12.5 MB GIF and its script) into a commit of PR #268. Add
  files by name, or run `git status --short <dir>` first and read the list.

## 11 Nov 2026, result box
- A one-off script run inside the lab's agents container shares its memory with the live service: 4 km chips 16 at
  a time took 2.7 GB and the kernel killed it (the container restarted). Work in small batches, save after each,
  cap the concurrency, and make the script stop itself at a memory limit.
- `bench.py run --only` takes names separated by spaces. With commas it matches nothing and writes an empty run.
- Do not run pytest from inside `src/`: it writes `src/data/traces/`, which uv then reads as a broken workspace
  member (`make check` fails). Run it from the repo root.
- A precision drop after a checker change is not the checker's until the rounds say so: the first round is drawn
  before any result is checked. Compare the first rounds, then the labels on the same places, before judging.
- A scorer "miss" can be a hole in the truth (NAS Fallon is two OSM points). Look at where the accepted misses lie
  before counting them against a change.

## 2026-11-11 — `git add docs` picked up the untracked ms2 slides files again
- Mistake: `git add docs tasks ...` staged `docs/ms2/slides/kmeans.gif` and `kmeans_gif.py` (untracked, not mine);
  pushed in 036d395, untracked again in the next commit. Same mistake as 26111bc / 31465d0.
- Rule: stage by file name (`git add <path> <path>`), never a directory, while untracked files of other work sit in
  the tree; read `git status --short` before the commit, not after.
