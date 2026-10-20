# MS2 submission checklist

Run this on the `milestone2` branch after tonight's PRs are merged, before the commit hash goes on Canvas
(due Tue 20 Oct 2026, 22:00 ET). It is for a person or their coding agent. Rules for whoever runs it:

- Work through every box. Tick it only after the verify command or check passes.
- **Never delete or `git rm` anything without listing the candidates and asking first.** Section 2 is a list of
  candidates, not an instruction to delete.
- The brief is `CourseMaterials/Milestone 2 _ AC215.md` (sections 1, 2, 4, 5 apply; section 3 is for LLM teams).
  Template layout: https://github.com/dlops-io/project-setup-template/tree/milestone2.
- Bias: the goal is a repo a TF can navigate in Q&A. When in doubt, remove rather than add.

## 0. Decide first (blocks the rest)

- [ ] **Baseline model.** Current team line: no trained baseline; the preprocessing pipeline plus seed-vector
      dot-product search is the model. If this is still the case make sure `README.md` states in one sentence why there is no trained model (modeling not core component of our product, data processing and querying is).
- [ ] **D12** (`docs/decisions.md`) is still `[PROPOSED]`. Either decide it and bump the CONTEXT status line, or leave
      it marked proposed and make sure no code or README claims it as decided.
- [ ] **Decision numbering across branches.** `main` has D1–D15; `probe` adds D16–D18 and bumps CONTEXT to v5 while
      `main` is at v3.1. After merging, `grep -n '^## D' docs/decisions.md` shows each number once, in order, and the
      CONTEXT status line is the newest one.

## 1. Required deliverables (brief, "Deliverables" section)

| # | Brief asks for | Where it lives | Verify |
|---|---|---|---|
| 1 | Screenshot of running VM/instances | `docs/milestones/ms2/vm.png` (+ one line in `docs/milestones/ms2/README.md` saying what the VM is and what ran on it) | file exists, no project id or key visible in the screenshot |
| 2 | Dockerfiles + build instructions | `src/<component>/Dockerfile`, `src/<component>/README.md`, root `README.md` "Getting started" | `make build` succeeds locally; CI `docker` job green |
| 2 | `pyproject.toml` (uv) per container | `src/<component>/pyproject.toml` | every Python component has one; `uv lock --check` passes |
| 2 | `docker-compose.yml` / scripts | `docker-compose.yml`, `scripts/smoke.sh`, `Makefile` | `make up` serves the map on :3000 and the API on :9000 with no extra steps beyond `cp .env.example .env` (and `.env` must not be required at all) |
| 2 | Pipeline documentation + exact run instructions | root `README.md` (one copy-pasteable block from clone to result), `src/README.md` (component table) | a teammate who has not touched the repo follows it in under 10 minutes |
| 2 | Evidence it works end to end: logs + small sample input → output artifact | `docs/milestones/ms2/run-<run_id>.log` and `docs/milestones/ms2/output-<run_id>.json` (or `.geojson`); the `run_id` comes from `earthgrep.runlog` | the log and output cite the same `run_id`; the README says which command produced them |
| 2 | Basic data/version tracking | `data/README.md` + each job README: AEF dataset version (V1 annual, year), source (Source Cooperative mirror vs Google bucket), tile list or bbox, and the layer format version (D4). If DVC is initialised, `data/sample.dvc` is committed and the remote is named; if not, `data/README.md` says so and documents versions by hand | every container README names the data version it reads; the DVC claim itself is verified by command in section 8, not by reading a README |
| 4 | Ingestion + preprocessing pipeline, containerised | `src/ingest`, `src/labels` (jobs profile in compose) | `docker compose run --rm ingest ...` on the sample bbox completes and writes to `/data/layers` |
| 4 | Baseline model (or the agreed justification, section 0) | `src/probes` or one sentence in `README.md` | matches the section 0 decision |
| 4 | Experiment logs + planned next iteration | `docs/experiments.md`, `docs/feasibility.md`, `docs/reports/`; "next" is a short list at the end of `docs/experiments.md` | numbers cite a `run_id` or report file |
| 5 | Mock-up / wireframe + minimal app skeleton with UI ↔ backend | `src/frontend` (MapLibre page), `src/api`; the MS1 mock-up image copied or linked at `docs/milestones/ms2/mockup.png` | click on the map → POST `/api/search` → result drawn or a clear placeholder message; `scripts/smoke.sh` exercises that path (replace the current "expect 501" check once search returns real results) |
| all | Submission | `milestone2` branch head, full 40-char hash on Canvas | `git rev-parse origin/milestone2` matches what was pasted; CI green on that commit |

- [ ] `data/sample/` is no longer just `.gitkeep`: it holds the small offline layer the compose stack and tests run on
      (one tile or a bbox crop at the ANN level), small enough for git or tracked by DVC. `make test` and `make smoke`
      pass offline with it.
- [ ] Attribution line for AlphaEarth (CC-BY 4.0) and OSM (ODbL) is shown in the frontend and in `data/README.md`.

## 2. Remove what is not MS2 (list, then ask, then remove)

Candidates found on 19 Oct on `main` plus the `ms2/repo-tidy` and `probe` branches. Confirm each with the team lead
before deleting; after deleting, fix every reference (section 7).

- [ ] MS3 components: `src/agents`, `src/mcp`, and `src/probes` unless section 0 keeps it. When removed, also drop
      them from the CI `docker` matrix (`.github/workflows/ci.yml`), the `make build` loop, `src/README.md`,
      the root README layout block, `docker-compose.yml` (not listed today, check anyway) and D2's component table
      (add a dated note under D2 rather than rewriting history).
- [ ] `experiments/`: cut from the branch. Keep the evidence in `docs/experiments.md`, `docs/feasibility.md` and
      `docs/reports/`; make sure every number those docs cite still resolves to a file that remains (a `run_id`,
      a report or a GCS path). Remove `extend-exclude = ["experiments"]` from `pyproject.toml` and the
      `experiments` sentence from root `pyproject.toml`, `CLAUDE.md` and `README.md` once the folder is gone.
- [ ] `experiments/cluster10m/scripts/earlier-versions/` (goes with the above).
- [ ] `experiments/` is handled one way, decided before the merge: the item above cuts it from `milestone2`, while
      `ms2/repo-tidy` keeps it and adds `experiments/README.md`. Pick one, write the choice in
      `docs/milestones/ms2/README.md`, and check the branch matches: `git ls-files experiments | wc -l` is 0 if cut;
      if kept, `experiments/README.md` exists and the root README links it. Either way `main` keeps the folder.
- [ ] `docs/reports/2026-09-24-test5-seed-objects.pdf` (7 MB) and `...test6-osm-airports.pdf` (16 MB): the HTML
      versions stay; `ms2/repo-tidy` already drops the PDFs.
- [ ] Root `Earthgrep-MS1-Proposal.pdf` duplicate (moved by `ms2/repo-tidy` to `docs/milestones/ms1/`).
- [ ] Untracked `MS1/review-and-alternatives.md`: commit it under `docs/milestones/ms1/` or leave it out; do not
      leave it untracked on the submission machine.
- [ ] `docs/ideas-shortlist.md`, `docs/project-description.md`: archive (as `ms2/repo-tidy` does) or drop.
- [ ] `infra/`: today it is only a README saying "empty". Either it gains the VM/bucket script used for the
      screenshot in section 1, or it is removed and the plan sentence moves to `docs/CONTEXT.md` §13.
- [ ] README placeholder row "_teammates: add yourselves_" and the stale "Status:" line.
- [ ] Stubs that no longer need to exist once search works: the 501 in `src/search/app.py`, the "expect 501" line in
      `scripts/smoke.sh`, "bbox filtering not implemented" in `src/index/app.py` if bbox is now used by search.
      Remaining stubs must say which milestone delivers them and point at a README.

Checks after removals:

```bash
grep -rn 'agents\|mcp\|probes\|experiments/' README.md CLAUDE.md Makefile docker-compose.yml .github src/README.md docs/*.md | grep -v 'MS3'
grep -rn 'NotImplementedError\|501\|TODO\|FIXME\|XXX' src --include='*.py' --include='*.js' | grep -v tests/
git ls-files | xargs du -k | sort -rn | head        # nothing over ~2 MB without a reason written down
```

## 3. Layout defensible against the course template

The template has one folder per service, each with `Dockerfile`, `pyproject.toml`, `README.md`, source and `tests/`,
plus root `docker-compose.yml` and `.env.example`. Ours matches that shape under different names. Check:

- [ ] `src/README.md` has a table mapping template names to ours, so a TF sees the correspondence at once:
      `data-collector` → `ingest` + `labels`; `data-processor` → `ingest` (pooling) + `common/earthgrep`;
      `model-training` → `probes` (or "no trained model at MS2, see README") ; `model-deploy` → `index` (the served
      model is the indexed embedding); `api-service` → `api` + `search`; `frontend-app` → `frontend`;
      `deployment` → `infra`; `mcp-service`, `ml-workflow` → MS3, not in this branch. The course workbooks' per-container
      `docker-shell.sh` corresponds to `make up` / `docker compose run --rm <job>`; say so in the same table.
- [ ] Every `src/<component>/` has exactly: `Dockerfile`, `pyproject.toml` (not `frontend`, say so in its README),
      `README.md`, `earthgrep_<component>/`, `tests/`. Nothing else at that level.

```bash
for d in src/*/; do echo "$d: $(ls "$d" | tr '\n' ' ')"; done
```

- [ ] Every component README answers, in this order and nothing more: what it does (2 lines), how to run it
      (one command locally, one in Docker), inputs and outputs (paths under `data/`, data version), what is stubbed
      and when it lands. Target under 40 lines.
- [ ] Root `README.md`: what it is (one paragraph), how to run (one block), layout (one block), team, links to docs.
      Course background, resources and prior-work lists move to `docs/` (as `ms2/repo-tidy` starts to do).

## 4. Code: simple, one-line block comments, no vestige

Standard: a TF should read any file top to bottom in a few minutes. Existing style to keep: module docstring says
what the file does and cites the decision it implements (`docs/decisions.md Dn`); short function docstrings where the
name is not enough; one comment line above a logical block saying why, never what the next line obviously does.

- [ ] No file in `src/` over ~250 lines; no function over ~40 lines. Split by responsibility, not by line count.
      `registry_eval.py` on the `probe` branch (417 lines) is the first candidate.

```bash
find src -name '*.py' -not -path '*/tests/*' | xargs wc -l | sort -rn | head
```

- [ ] No commented-out code, no unused imports or functions, no `# old`, `# v1`, `_old`, `_v2`, `tmp` names.

```bash
uv run ruff check --select F401,F841,ERA .      # unused imports/vars; ERA = commented-out code
grep -rn '^\s*#.*\(def \|import \|return \|=\s\)' src --include='*.py' | grep -v tests/   # commented-out code by eye
grep -rni 'old\|legacy\|deprecated\|hack\|workaround\|temporary' src --include='*.py' --include='*.js' | grep -v tests/
```

- [ ] No abstraction used once: no base classes with one subclass, no config knob nothing reads, no helper called
      from one place that is shorter inline. `grep -rn 'EARTHGREP_' src .env.example` shows every setting read somewhere.
- [ ] Nothing copied between components: shared helpers live in `src/common/earthgrep` only.
- [ ] Comments: one line, start with why. Delete any comment that restates the code, any multi-paragraph comment
      that belongs in a README, and any comment that references a test number without a link to its report.
- [ ] Every public function in `src/` is type-annotated (ruff `ANN` is on) and `make check` passes.
- [ ] Tests: each component has tests that run offline on `data/sample`; network tests are marked `@pytest.mark.network`;
      no test is skipped, commented out or asserts nothing. `make test` passes and coverage is at or above the floor.
- [ ] Frontend `app.js`: one file, no dead handlers, no features behind flags that do not exist yet.

## 5. Decision markers

Keep the existing convention, nothing new: in prose `[fact] [calc] [decision] [open] [verify]`; in code a comment or
docstring citing `docs/decisions.md Dn` or `docs/CONTEXT.md §x`.

- [ ] Every `[open]` or `[verify]` in `src/` names the decision or section that tracks it.
- [ ] Every `Dn` cited in code exists in `docs/decisions.md`, and the code does what that D says (spot check D3 tiers
      read from `Settings.tiers`, D4 layer format, D6 cell ids, D11 eval protocol).
- [ ] Any assumption made tonight on an `[open]` item (ANN library, tier levels, sample bbox, data version) is written
      as a one-line comment at the point of use and as a dated entry in `docs/decisions.md`; CONTEXT status line bumped.
- [ ] `regions.py` "[verify] rough box from memory" is either verified against a source or stays flagged; no silent fix.
- [ ] `.env.example` comments still match the decisions they cite after merges.

```bash
grep -rn '\[open\]\|\[verify\]\|\[decision\]\|D[0-9]\+' src .env.example docker-compose.yml --include='*.py' --include='*.toml' --include='*.yml' --include='*.example' | grep -v tests/
grep -on 'D[0-9]\+' -r src --include='*.py' | sed 's/.*://' | sort -u          # compare with: grep -o '^## D[0-9]*' docs/decisions.md
```

## 6. Docker and compose

- [ ] One Dockerfile shape for all Python components (uv base image, pinned tag, two-layer `uv sync --frozen`,
      `--no-dev`, non-interactive). Differences between Dockerfiles are only the package name, port and CMD.
      `diff src/ingest/Dockerfile src/api/Dockerfile` shows nothing else.
- [ ] Course Dockerfile conventions (mega-pipeline workbook, L02 §9, L03 §6.3): every Python image runs as a non-root
      user (`useradd ... app`, `USER app`, `COPY --chown=app:app`), sets `PYTHONUNBUFFERED=1` so logs are not lost
      when a job dies (the run evidence in section 1 depends on it), and `.gitignore` lists `secrets/` so a key file
      dropped into the course's `<component>/secrets/` layout can never be committed. On 19 Oct none of the three
      holds: images run as root, `PYTHONUNBUFFERED` is unset, `secrets/` is not in `.gitignore`.

```bash
grep -L 'USER app' src/*/Dockerfile | grep -v frontend              # must print nothing
grep -L 'PYTHONUNBUFFERED=1' src/*/Dockerfile | grep -v frontend    # must print nothing
grep -n '^secrets/' .gitignore                                      # must print one line
```

- [ ] Each image builds from the repo root and `.dockerignore` keeps `data/`, `docs/`, `.git`, tests out.
- [ ] `docker-compose.yml`: only services the stack needs tonight; jobs under `profiles: [jobs]`; health checks on all
      services; no secrets, no absolute host paths; `.env` optional (`required: false` stays).
- [ ] Containers receive credentials only via env or mounted files (`.env.example` lists names, never values).
      `git log -p | grep -i 'api_key\|secret' ` is empty and the CI `gitleaks` job is green.
- [ ] `make up` from a clean clone with no `.env` works. Record the exact commands and their output in
      `docs/milestones/ms2/README.md` (this doubles as the run evidence in section 1).

## 7. Docs consistency after everything above

- [ ] `README.md`, `CLAUDE.md`, `src/README.md`, `docs/CONTEXT.md` §5.1 and D2 list the same components, in the same
      order, with the same milestone tags.
- [ ] No link in `README.md` or `docs/*.md` points at a removed path (`experiments/`, `MS1/`, `src/agents`, ...).

```bash
grep -rhoE '\]\([^)#:]+' README.md CLAUDE.md docs/*.md src/*/README.md | sed 's/\](//' | sort -u | while read p; do [ -e "$p" ] || [ -e "docs/$p" ] || echo "missing: $p"; done
```

- [ ] `docs/CONTEXT.md` status line reflects tonight's merges; roster `[verify]` resolved against README.
- [ ] Every `run_id` quoted in `docs/experiments.md` and `docs/feasibility.md` resolves to a file still in the repo or
      a named GCS path.

## 8. Final gate

- [ ] `make check && make test && make smoke` pass locally on the `milestone2` head.
- [ ] DVC claim verified by command on the `milestone2` head, not by reading a README. Exactly one of the two holds:
      (a) DVC is real: `.dvc/config` is tracked, `git ls-files '*.dvc'` lists `data/sample.dvc`, `dvc remote list`
      names the bucket and `dvc status` is clean; or (b) DVC is not used: none of those exist and no file in the repo
      says data is versioned with DVC. On 19 Oct the repo is in neither state: root `README.md` says "versioned with
      DVC" while `data/README.md` says DVC is not initialised and `.dvc/` does not exist.

```bash
grep -rni 'dvc' README.md CLAUDE.md docs/*.md src/*/README.md data/README.md   # every hit must match the state below
git ls-files .dvc '*.dvc'; test -f .dvc/config && uv run dvc remote list && uv run dvc status
```

- [ ] CI green on that commit (all five jobs).
- [ ] `git status` clean, no untracked files, `.DS_Store` not tracked.
- [ ] `git rev-parse HEAD` on `milestone2` is the hash pasted into Canvas; `git push origin milestone2` happened before.
- [ ] Each teammate can, from a cold start, run one component and explain one file outside their own work.
