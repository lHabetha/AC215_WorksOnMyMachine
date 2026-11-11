# MS2 presentation deck (20 Oct 2026)

Decisions from Luca: demo at the end (3 min), deck at docs/ms2/slides/index.html + artifact link,
dark map-like style, names only on title slide. Demo query: golf courses in Massachusetts (my call).

- [ ] Opus (high) agent: research docs/ms2 + brief, draft slide text with file:line source per number -> scratchpad/draft.md
- [ ] Verify: independent fact-check of every number in the draft against the repo
- [ ] Build single-file HTML deck (arrow keys, print to PDF), screenshots from docs/ms2/screenshots
- [ ] Render check in browser; tells check (em-dashes, buzzwords, slogan colons)
- [ ] Publish artifact; write file to docs/ms2/slides/index.html (not committed)
- [ ] Review section below

## Review (20 Oct 2026)
- [x] Drafted by an Opus (high) agent with path:line sources; independently fact-checked by a second Opus (high) agent:
      114 OK, 4 wrong (3 in speaker notes, 1 roadmap headline), 15 imprecise. All wrong items and the visible imprecise ones fixed.
- [x] Deck: docs/ms2/slides/index.html (+ ms1-wireframe.png cropped from the submitted MS1 PDF p.2, notes.md = speaker notes + sources).
      Images reference ../screenshots. Not committed.
- [x] Rendered in Chrome at 1197x902; fixed stretched step cards, overflowing tiles, clipped command block, diagram text.
- [x] Tells grep: no em/en-dashes, banned words or exclamation marks in slide text.
- [x] Artifact: https://claude.ai/artifact/HTQe3jQe2omQtn6CJiTyLu
- Open for the team: VM screenshot (brief §1) does not exist in the repo; AlphaEarth year range (2017-2024 vs 2025) left as "one layer per year";
  MCP left off the roadmap slide; demo needs the shared password; surnames for Alvin and Nic taken from MS1 docs (stealth note in ground-truth.md:45).

## Revision 2 (20 Oct 2026, evening)
- [x] Slide 2: columns back to bullets left / steps right; new Opus text (LLM finds examples, averaged, top 100, Haiku checks).
- [x] Old slide 3 split: slide 3 = diagram with container chips per VM, one caption; slide 4 = table of VMs, machines,
      containers, purpose + compose/deploy/firewall/secrets/service-account lines. Deck is now 10 slides.
- [x] Opus wrote both; checker verified: slide 3 had 2 wrong (bucket drawn outside GCP; traces written by App VMs, not core), fixed;
      slide 4 had 0 wrong, 2 imprecise (profiles plural), fixed; footnote for the omitted index/whoami containers.
- [x] Duplicate secrets line removed from the laptop/CI slide (now slide 5).
- Flag for Linus: "no key files" (service accounts) is supported by infra/gcp/create.sh and iam.sh but stated in no doc.

## 2026-11-02 — Search agent v2 orientation (Luca)

- [x] Deep dive into `src/agents/earthgrep_agents/v2/`, `Agents_Docs/`, `docs/agent/` (4 parallel agents + own reads)
- [x] Overview with diagrams: `Agents_Docs/agent-overview.html` (system, message flow, prompt layers, quality pipeline, phased plan)
- [ ] Settle the §9 questions with the team (metric, truth set, dev budget, prompt approval, multiyear ordering)
- [ ] Phase 1: 20-query benchmark with OSM truth and a scorer on the chat API (3 repeats, keyed by prompt_version)
- [ ] Phase 2: code-level wins (potential_results from the data, union of rounds, refine by default, rejected examples as negatives)
- [ ] Phase 3: checker-prompt loop on E3 chips; orchestrator prompts as weekly regression after the multiyear rewrite lands

Review: no code changed. Claims in the HTML were verified against the code (DRAFT banner sent, can_search hint,
dead "Refine:" suffix, refine ignores rejected examples, no v2 traces). Local checkout cannot run `make test` yet
(no Python 3.14 / .venv); 242 iCloud "name 2.ext" duplicates present.

## 2026-11-08 — Agent quality benchmark on the luka lab (Luca), branch `bench/quality`

Plan: `~/.claude/plans/mellow-scribbling-moon.md`. Decision D37. Budget ≈ $75 on Luca's key.

- [x] `src/agents/earthgrep_agents/v2/evals/quality.py`: shown places from the job events, hold-out of the examples,
      edge-distance matching, precision / recall / precision_yes, per-query aggregate; 10 unit tests
- [x] `v2/evals/truth_osm.py`: every matching OSM object from PostGIS via the osm_pg SQL builders (postgis-marked test)
- [x] `scripts/bench_queries.py`: 20 queries (US + EU; nuclear FR, military NV, solar TX ...), CORE of 8, TRUTH specs
- [x] `scripts/bench.py`: `--core`, `--truth-dir`, quality columns per row, `quality` + versions in run.json,
      `truth` and `spend` subcommands, compare with P/R and `~` noise marker, `--wandb`
- [x] `scripts/bench_wandb.py` + root dependency group `bench` (wandb 0.31 installs on Python 3.14; lock updated)
- [x] Docs: D37, CONTEXT status v7, agent README evals, lab README §4b runbook
- [x] Deployed bench/quality to luka (4b31ea3), ubuntu clone + `uv sync --group bench` on the VM (via SSM Run Command)
- [x] Truth built on the VM (all 20 in ~30 s; wind_ia had 0 OSM plant polygons → cemetery_ri), version 89ed6b275b,
      committed (675cb7a, 1.0 MB). Largest: cemetery_ri 707 / 149 counted, solar_ma 937 / 242; smallest nuclear_fr 24.
- [x] Luca: W&B on CoreWeave Forge (entity `earthgrep`, project `earthgrep-bench`), password file, email in the lab DB
- [x] Smoke run ($0.49): golf_ma P 0.86 R 0.19 (85 shown, 320 held out); nuclear_fr shown 0, recall 0 (4 rounds, $0.36,
      6 min): the agent says the French orthophotos are pixelated over the plants, Haiku rejected most French examples,
      8 foreign ones accepted. The blur / high-security case is captured by the benchmark.
      W&B: https://forge.coreweave.com/wandb/earthgrep/earthgrep-bench/runs/y5ek64sc
      Lessons: bench must target https (secure cookie; http://127.0.0.1 gives 401 after login); `tail -N` fails in the
      VM login shell (use `tail -n N`); SSM `commands` as one line per entry, not base64 blobs.
- [x] Baseline attempt 1 (`-baseline`): died on the Anthropic monthly usage limit after repeat 0 (19/20 passed the
      rules, $5.22); 24 jobs failed in seconds, then the API's 30 jobs/user-hour limit refused the rest. Luca raised
      the limit. Fixes: bench waits out a 429 and stops after 3 failed jobs in a row; lab.env allows 120/hour (8bb624b).
      Repeat-0 numbers: 5 queries showed nothing (airports FR, camp VT, nuclear FR, prison TX; military NV P 0);
      golf MA 0.92/0.19, golf IDF 0.86/0.78, cemetery RI 0.82/0.37, solar TX 1.00/0.00 (examples only).
- [x] Baseline rerun `baseline-r2` (`--max-usd 18`) in tmux `bench`, live W&B run
      https://forge.coreweave.com/wandb/earthgrep/earthgrep-bench/runs/tpbqua49
      Died 8 Nov 23:07 UTC after 45/60 prompts ($11.14, 44 passed): the kernel OOM-killed the lab's Redis (4 GB tool
      cache, no maxmemory), the API answered the status poll with a 500 and the bench crashed on `j["status"]` with
      nothing on disk. Rows 0-44 recovered from the W&B history (no events); bench now appends rows as they finish,
      survives API outages (10 min cap) and has `--resume`.
- [x] Baseline done (9 Nov, resumed): 59/60 pass the rules, macro P 0.50, R 0.12, P_yes 0.79, $15.29, 138 min.
      Local copy bench-runs/20261108-1625-8bb624b-baseline-r2 (from S3). Per query (P / R, mean of 3):
      golf_ma .89/.19, golf_fr_idf .87/.72, solar_ma .78/.12, solar_tx .82/.02 (8 shown), solar_es_ext .85/.19,
      airports_co .98/.02, airports_fr_bre .71/.06, camp_vt .01/0, camp_fr_cvl .05/.01, quarry_vt .52/.19,
      quarry_es_gal .70/.09, nuclear_fr 0/0 (2 shown), military_nv .39/.01, military_fr_ges .54/.04,
      cemetery_ri .74/.23, landfill_oh .30/.04, marina_ma .41/.31, prison_tx 0/0, wastewater_nj .04/0,
      datacenter_va .49/.25. Repeats agree within ~0.1 except military/landfill (0.3-0.9 spread).
      Readings: (1) recall is capped by k=100 (golf_ma 82 shown vs 340 truth: ceiling .24, got .19), so recall
      mostly measures k, precision measures the seeds; (2) the checker rejects most examples for military (7/152,
      4/120), nuclear (11/45), airports CO (29/87): seed finding fails upstream; (3) P_yes is .8-1.0 wherever Haiku
      says yes, so the checker is trustworthy when positive; (4) nuclear_fr leaves only 3 held-out plants after the
      examples: recall is meaningless there, judge it by shown/precision.
- [x] Plan the seed-finding changes + the censored-imagery rule (10 Nov, plan approved; k stays, Luca).
- [ ] PR `bench/quality` → main

## 2026-11-10 — Seeds and censored imagery (Luca), branch `agent/seeds` off `bench/quality`

Numbers and decisions live in `docs/agent/experiment-log.md` (one row per run, one entry per experiment).

- [x] E1 censored-imagery rule (checker prompt) + E1b lenient censored examples + E1c one wider look when unsure
- [x] E2 OSM candidates nearest the card's typical size (3x pool), E3 chips up to 4 km, E4 recall ceiling in the bench
- [x] Tests, ruff, make check; pushed; deployed 301347e to luka (10 Nov 15:45 UTC)
- [x] R0: old vs new checker prompt on FR nuclear/military (check_calibration in the agents container, $0.5; prompt v2 kept)
- [x] SEED 8x2 run `seeds` (W&B pnh06zs9, $4.78): example acceptance doubled on the hard concepts, shown precision
      within the spread; no bisect needed. Prompt v2 rerun `censorv2` (W&B de3wfnyp, $2.01): kept.
- [x] D38, CONTEXT v8, READMEs, lessons
- [x] Three `all_*` recall queries (Luca): truth copied from the base queries, set_scope doc change so "all" sets 500
      (tested: all_golf_ma recall 0.21 -> 0.63 at 250 shown)
- [x] Final 23x3 `final` (W&B lj7l03bx, $18.56): 20-query macro P 0.50 -> 0.46, R 0.12 -> 0.13; all_* recall 0.48;
      datacenter_va and solar_ma lost precision beyond their spread
- [x] E2 bisect `e2off` ($1.91): E2 off restores solar_ma, datacenter_va, quarry_vt -> E2 off by default (4c02761)
- [x] `e2offmil` (W&B bcrr4abx, $1.32): military acceptance holds without E2 (10 % / 16 % vs 5 % / 3 % baseline)
- [x] PR `agent/seeds` on #260
- [x] 11 Nov: empty rows traced to `finalize()` showing the latest round over the agent's show; fixed (03897b7),
      rerun `showfix` (W&B 32nm0n2p, $2.13): 4 queries x 2, macro P 0.44 -> 0.68, no empty rows
- [x] 11 Nov: the checker judges a search result's box as a part of the thing (afe2164). Offline: yes on true
      results 81 -> 108 of 156. Lab `resultbox` (W&B khsuptoe, $1.73): airports_co shows 23 and 48 places instead
      of 5 and 7 at P 0.94, recall 0.08 -> 0.29; marina_ma unchanged; military_nv fell for another reason
      (experiment log, "Result box"). Kept.
- [ ] Open: military_nv truth holds NAS Fallon as points only and counts ranges the card does not describe; the
      default show includes `likely_no` places; solar_tx is checked on 2022 images for a 2025 search
- [x] 11 Nov, offline ($0): default show without `likely_no` places: final run P 0.52 -> 0.59, R 0.169 -> 0.149;
      yes only P 0.78, R 0.140, 5 empty rows (experiment log). Not changed: product choice for Luca and Linus

Review (8 Nov): ruff, format, ty and the agents suite pass; dry run of `quality.score` on a real v2 message played on
the fakes (100 results, 80 shown, examples via the chat-detail fallback) gives the expected hits / recall. Not
verified: the truth builder against the real PostGIS (needs the VM), the W&B upload (needs an account), a live run.
- [x] 9 Nov: lab Redis capped live at 2.5 GB, `volatile-lru` (evicted 28k old chip keys, all job keys kept). Lost on a
      Redis restart; the durable fix (maxmemory or a shorter chip TTL in compose) is Linus's call.

## 2026-11-11 (evening) — milestone wrap-up: findings page, Anthony's benchmark, path to main (Luca)

- [x] Outstanding run: `hideno` (4683c2b, started 21:16 UTC) had finished, 8 of 8, $2.01; pulled from S3, logged
      (experiment log, "Default show"): macro P 0.57 -> 0.70, R 0.19 -> 0.14 against resultbox
- [x] `main` merged into `agent/seeds` (18d4cf2): one conflict, `docs/decisions.md` (D37, D38 next to D39). Merged
      tree: ruff, format, ty, lock pass; pytest 1057 passed, 2 failed (`test_mirror_cache.py`, identical to main,
      macOS hole punching); frontend typecheck, lint, 217 tests pass. Deployed to luka.
- [x] `scripts/bench_anthony.py`: Anthony's six year and change queries (five New England, one MA 2019); no truth,
      judged on rules, regions, years, direction; `bench.py` gives truth-less rows `shown` and `yes_shown`
- [x] `bench.py` bug: the progress line needed a precision, so a set without truth crashed after its first row
      (first `anthony` launch, W&B `c7o3n1ig`, one job spent, row lost); fixed (144ffd5)
- [x] `docs/agent/findings.md`: benchmarks, W&B use, the seven changes, where the numbers stand, path to main
- [x] Anthony run on the lab (W&B `7s6ot7n1`, $1.76, 14.3 min): 11 of 12 pass; all rows have the asked regions,
      years and direction; golf finds no new courses; the failed row is a rule (refine direction 64 vs 65 numbers
      on a change search), not fixed. In findings.md and the experiment log
- [ ] Open for Luca: point PR #268 at `main` (merges #260 with it); CI is red for billing, not code; a full 20 x 2
      run on the current build (about $10 to $12) has not been done
