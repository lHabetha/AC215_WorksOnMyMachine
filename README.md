# Earthgrep — team "Works on my Machine"

Harvard AC215 / APCOMP 215, Advanced Practical Data Science (MLOps & LLMOps), Fall 2026.

> Status: MS1 submitted ([`docs/milestones/ms1/Earthgrep-MS1-Submitted.pdf`](docs/milestones/ms1/Earthgrep-MS1-Submitted.pdf)); feasibility tests 1–8 done ([`docs/feasibility.md`](docs/feasibility.md)); Experiments 1–5 on GCP done ([`docs/experiments.md`](docs/experiments.md)); ingest, ANN index and evaluation working in `src/`, other components are skeletons; working towards MS2 (20 Oct).
> Everything in this repo is a starting point and open for adjustment.

## What we are building

Earthgrep is a search engine for the physical world. Click on a solar farm on a map and get every place in the US that looks like one. Type "greenhouses in Spain built since 2020" and get polygons, a count per region and a confidence, in seconds. The same thing is callable from a REST API and from an AI agent through MCP. The name says what it is: `grep`, but over the ground instead of over text.

The heavy lifting is done by Google's **AlphaEarth Foundations Satellite Embedding** dataset: for every 10 m × 10 m patch of land, for every year 2017–2025, a 64-number unit vector in which physically similar places point in nearly the same direction. We do not train a foundation model. We build the instrument on top of it:

- **Ingest:** read the public COGs once, write pooled 300 m and 100 m layers for the contiguous US (Europe later), versioned with DVC.
- **Labels:** OpenStreetMap tags (solar farms, greenhouses, quarries, ports, airfields, …) and EIA generator records, spatially joined to our grid.
- **Concepts:** tiny logistic-regression "probes" on the 64 numbers, trained from OSM positives, versioned with their evaluation and threshold.
- **Objects:** connected components of high-scoring cells → polygons with area, centroid and confidence.
- **Change:** "high concept score in 2025, low in 2019", validated against EIA commissioning dates.
- **Language:** an LLM planner maps text to tags + region + seeds; a vision-model verifier checks Sentinel-2 chips of the top hits. LLMs never touch the vector layers.
- **Serving:** FastAPI, MapLibre frontend, MCP server, Docker, GitHub Actions CI, Cloud Run, one index VM, GKE for the final deployment.

The trained model is small and the system around it is large, by design. There is no GPU in the serving path.

More background: [`docs/CONTEXT.md`](docs/CONTEXT.md) (the shared context for teammates and their coding agents: data specs, architecture, conventions, evaluation, open decisions) and [`docs/README.md`](docs/README.md) (index of all docs). The first narrative description and the idea shortlist are in [`docs/archive/`](docs/archive/).

## Team

| Name | GitHub |
|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) |
| Luca Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) |
| Anthony Sciola | [@asciola](https://github.com/asciola) |
| _teammates: add yourselves_ | |

## Data and resources

All data is public; sources, compute plan, tooling and prior work are in [`docs/resources.md`](docs/resources.md).

Required attribution wherever the data or derived layers are shown: *"The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind."* (CC-BY 4.0)

## Milestones

| Milestone | Due (21:00 ET) | Branch |
|---|---|---|
| MS1 Project proposal | 29 Sep 2026 | — (PDF on Canvas) |
| MS2 MLOps infrastructure | 20 Oct 2026 | `milestone2` |
| MS3 Integration & deployment | 12 Nov 2026 | `milestone3` |
| MS4 Design & development | 1 Dec 2026 | `milestone4` |
| MS5 Deployment & final delivery | 11 Dec 2026 | `main` |

## Where things live

| folder | what is in it |
|---|---|
| [`src/`](src/) | the application: one uv workspace, one folder per component, and what runs in MS2 ([`src/README.md`](src/README.md)) |
| [`experiments/`](experiments/) | frozen research (feasibility tests 1–6, Experiments 1–5); not imported by `src/` ([`experiments/README.md`](experiments/README.md)) |
| [`docs/`](docs/) | write-ups, decisions, meeting notes, the MS1 proposal and the MS2 runbook ([`docs/README.md`](docs/README.md)) |
| [`data/`](data/) | git-ignored local data; layout in [`data/README.md`](data/README.md). Large data lives in `gs://earthgrep-dev-layers/` |
| [`infra/`](infra/) | GCP scripts and manifests |
| [`scripts/`](scripts/) | repo scripts (`smoke.sh`, the CI compose smoke test) |

At the root: `pyproject.toml` + `uv.lock` (workspace and shared lint/test config), `Makefile`, `docker-compose.yml` (local stack on `data/sample`), `.env.example` (copy to `.env`, never commit values).

**Run MS2:** see [`docs/ms2/README.md`](docs/ms2/README.md).

### Getting started

Needs uv ≥ 0.12 and Docker.

```bash
make sync      # uv sync --all-packages (Python 3.14 workspace)
make hooks     # once per clone: pre-commit hooks (ruff, ty, lock check, large files, private keys)
make check     # lint + types + lock, as in CI
make test      # unit tests with coverage floor; `make test-network` for tests that read real data
make up        # docker compose up --build, then open http://localhost:3000
make smoke     # compose up, check health end to end, compose down (as in CI)
```

## How we work

- `main` is protected; work on feature branches and open PRs. `milestoneN` branches are tagged at each submission.
- Every component ships with a Dockerfile, `pyproject.toml`, README and tests, and runs offline on `data/sample/`.
- Decisions go in `docs/CONTEXT.md` (bump the status line) and `docs/decisions.md`; feasibility results go in `docs/feasibility.md`.
- Secrets never enter the repo.
