# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Earthgrep (Harvard AC215, team "Works on my Machine"): a search engine over Google's AlphaEarth Satellite Embedding dataset (64-d int8 unit vectors per 10 m pixel per year, 2017–2025). Concepts (solar farm, airport, …) are tiny logistic-regression probes or seed-vector dot products over pooled layers; no foundation model is trained and LLMs (planner, verifier) never touch the vector layers.

**MS2 state (20 Oct 2026):** the system that runs is described in `docs/ms2/README.md` and `docs/ms2/ground-truth.md` (a live agent plus a 40 m k-means index; no probes in MS2). Where this file disagrees with those, they win; `src/README.md` gives each component's status (live, MS1-era or stub).

MS1 is submitted (`docs/milestones/ms1/Earthgrep-MS1-Submitted.pdf` is the scope reference; it differs from `docs/milestones/ms1/proposal.html`). `src/` is one uv workspace; `ingest`, `labels`, `eval`, `probes` are MS1-era CLIs (`probes`: feasibility tests 9–13, not in MS2) and `mcp` is a stub (`NotImplementedError`). Structure, tooling and probe decisions are D1–D18 in `docs/decisions.md`; MS2 decisions are in `docs/ms2/ground-truth.md` section 15.

**Read `docs/CONTEXT.md` before design work.** It is the team's shared spec for coding agents: data specs, component table, cell-id and storage-layout conventions, evaluation protocol, open decisions, and agent rules (§16). Its legend matters: **[fact] / [calc] / [decision] / [open] / [verify]** — never silently assume an [open] or [verify] item; make the assumption explicit in a comment and in `docs/decisions.md`, and bump the CONTEXT status line when a decision is made.

## Layout

- `src/common/` — the `earthgrep` library every component imports (never copy helpers into a component): `aef` (COG access, `read_level` for any 10·2^k m level via overviews, de-/quantise), `levels` (`SearchTiers`), `grid` (provisional cell ids), `objects`, `runlog` (JSON logs with `run_id`), `config` (`Settings`, pydantic-settings), `schemas` (pydantic API models), `links`.
- `src/<component>/` — `ingest`, `labels`, `index`, `search`, `api`, `agents`, `mcp`, `probes`, `eval` (Python, package `earthgrep_<component>`), `tools`, plus `frontend` (Vite + React + TypeScript + MapLibre, built into the API image). Services expose `app.py` (FastAPI, `/health`); jobs expose `__main__.py` (argparse). Dockerfiles build from the repo root.
- Conventions enforced by ruff (incl. `ANN`: every function in `src/` is annotated; tests exempt) and ty (`make typecheck`). Config comes from `earthgrep.config.Settings` (pydantic-settings, `EARTHGREP_*` env / `.env`); in tests build it with `Settings(_env_file=None)`. Validate LLM replies against `earthgrep.schemas` models (e.g. `QueryPlan`). Mark tests that touch the internet `@pytest.mark.network`.
- MS2 search is `src/search` over the 40 m k-means cluster index (`docs/ms2/search.md`). The multi-tier settings (`Settings.tiers`, D3) belong to the MS1-era `ingest`/`index` code; read them from settings there, never hard-code.
- `docs/CONTEXT.md` — shared spec (above). `docs/feasibility.md` — results of tests 1–13. `docs/speed-plan.md` — why country-wide runs take ~1 h (HTTPS COG download, not compute) and the plan to pool once to disk/RAM. `docs/reports/` — finished test reports (`.html`, `.md`; PDFs over 5 MB live in `gs://earthgrep-dev-layers/reports/`, see `docs/archive/README.md`). `docs/README.md` indexes all docs; `docs/archive/` holds superseded ones. `src/README.md` and `experiments/README.md` give the per-folder status.
- `experiments/first-tests/` — tests 1–5 (solar, single tiles → 117 tiles). `aef.py` is the shared AEF helper module (tile lookup in `aef_index.parquet`, s3→HTTPS mapping, overview/window reads, de-quantisation, connected components, folium/Esri-chip/maps-link helpers).
- `experiments/first-osm-tests/` — test 6 (50 OSM airport seeds scored over all 1,532 contiguous-US tiles). Imports `aef` via `sys.path.insert(0, "../first-tests")`, so **scripts must be run from inside their own directory**. `osm.py` = Overpass client (cached, chunked, never bulk-`bb`) + OSM API v0.6 for outlines; `objects.py` = object-growing/ranking rules from test 5.
- `experiments/bench-40m/` — Experiments 1–2 (14–15 Oct 2026): compressed first pass + exact re-rank over the 40 m CONUS layer, and the M0–M4 showdown with OSM evaluation. Runbook `README.md`, numbers `RESULTS.md` (each cites a `run_id`), showdown report in `results/showdown-20261015T173607Z/`. Python 3.14: imports `earthgrep` from `src/common`. Large layers and runs live in `gs://earthgrep-dev-layers/`.
- `experiments/cluster10m/` — Experiments 3–5 (16–18 Oct 2026): 10 m k-means cluster index, 10 vs 20 vs 40 m study, concept atlas (370 concepts). VM job scripts (`scripts/`, not a uv project, not run by CI), reports and small CSV/PNG results; all large outputs (incl. the 185 MB NAIP gallery) stay in `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/`. Plain-language summary of Experiments 1–5: `docs/experiments.md`.
- `docs/milestones/ms1/` — proposal source `proposal.html` (all styling in its `<style>` block, body uses classes only), built PDF, and `change-notes.md` explaining revisions and still-open items.

## Commands

The `src/` workspace runs on Python 3.14:

```bash
make sync                                    # uv sync --all-packages (workspace)
make check                                   # ruff lint + format check, ty, uv lock --check (as in CI)
make test                                    # pytest with coverage floor (70 %); network tests skipped
make test-network                            # tests marked @pytest.mark.network (real Source Cooperative reads)
make ci-local / make ci-frontend             # what the per-PR GitHub jobs run, locally (docs/testing.md)
uv run pytest src/search                     # one component
make up / make e2e / make smoke              # laptop stack with a fake agent (:9000, password "dev") / one query / CI smoke test
docker build -f src/api/Dockerfile .         # images build from the repo root
```

Experiments are separate uv projects outside the workspace: `first-tests` and `first-osm-tests` stay on Python 3.12 (`docs/decisions.md` D9); `bench-40m` is on 3.14 because it imports `earthgrep` (see its README §1 for the venv-outside-iCloud note):

```bash
cd experiments/first-tests && uv sync
uv run test1_topaz_similar.py [--lat 34.20 --lon -119.18 --name oxnard]
uv run python -u test4_seed_search.py        # long runs: use -u for live progress
uv run report4.py                            # -> out/test4_report.html

cd experiments/first-osm-tests && uv sync
uv run python -u test6_airport_search.py [--resume]   # ~1 h, checkpoints every 50 tiles
uv run report6.py
```

Outputs go to `out/`, downloaded/cached data (78 MB tile index, Overpass cache) to `data/`; both are git-ignored and regenerable. `report5.py` and `report6.py` merge a hand-written `out/testN_reading.html` into the generated report.

Build the MS1 PDF (macOS, needs Google Chrome and `pdfinfo`): `docs/milestones/ms1/build.sh`. Report PDFs are printed the same way with headless Chrome (see `experiments/first-tests/README.md` for the flags; chips must be embedded as data URIs first).

## Data conventions that are easy to get wrong

- Read COGs from the Source Cooperative HTTPS mirror (`https://data.source.coop/tge-labs/aef/v1/annual/`), no login, range reads only; Google's `gs://alphaearth_foundations` bucket is requester-pays.
- De-quantise with `((v/127.5)**2) * sign(v)`; `-128` means masked (all channels). Vectors are unit length, so dot product = cosine similarity.
- COG internal overviews are re-normalised means of child vectors, so reading overview level k gives a valid `10·2^k` m layer with no pooling code (current tests use the 1/8 overview = 80 m).
- Never invent data specs (band order, quantisation, file naming) — cite the dataset README in code comments, as `aef.py` does.
- Bulk OSM goes through Geofabrik + `osmium`, not Overpass; Overpass only for small seed queries.
- Required attribution wherever data or derived layers are shown: "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind." (CC-BY 4.0); OSM data is "(c) OpenStreetMap contributors" (ODbL).
- Feasibility results tie every number to a coordinate with a satellite chip and Google Maps link so it can be checked by hand; keep that property in new tests. Coordinates recalled from memory are marked `[verify]`.

## Workflow

- `main` is protected: feature branches + PRs. `milestoneN` branches are cut at each submission (MS2 20 Oct, MS3 12 Nov, MS4 1 Dec, MS5 11 Dec 2026).
- GitHub Actions has 2,000 minutes a month and every push to a ready PR spends some (`docs/testing.md`, D45). Open PRs as drafts (drafts run no CI) and push when a piece is done, not every commit. Before merging, run `make ci-local` (or `make check` + `make test`; `make ci-frontend` for frontend changes), then mark the PR ready and squash-merge: one CI run per PR. While Actions has no minutes left, the local run is the check.
- Feasibility results go in `docs/feasibility.md`; decisions in `docs/CONTEXT.md` / `docs/decisions.md`.
- `CourseMaterials/` is git-ignored (course PDFs, not ours to redistribute) but may exist locally and is cited by `docs/milestones/ms1/change-notes.md`.
