# docs

## Start here

| doc | what it is | read it when |
|---|---|---|
| [`ms5/recluster.md`](ms5/recluster.md) | the full recluster of Nov 2026 (retraining at world scale with a quality gate): steps, gate, outputs, disk, cost | you check on the recluster or write MS5 |
| [`ms5/kubernetes.md`](ms5/kubernetes.md) | the app on Kubernetes (k3s on the App VMs): rollout, scaling demo with logs, open points | you write the MS5 deployment and scaling part |
| [`ms3/`](ms3/) | MS3 entry point: what changed since MS2, rubric map, how to reproduce, deploy and call the API | you want to grade or present MS3 |
| [`ms2/`](ms2/) | MS2 runbook and submission material: [`README.md`](ms2/README.md) (what runs, how to run it), [`ground-truth.md`](ms2/ground-truth.md) (the whole MVP in one file, incl. a repository tour), [`overview.pdf`](ms2/overview.pdf) (4-page summary), [`ci.md`](ms2/ci.md) (CI/CD) | you want to run or grade MS2 |
| [`agent/`](agent/) | search agent v2 (being built): [`README.md`](agent/README.md) (how a message runs, where the code lives, how to run it), [`multiyear.md`](agent/multiyear.md) (proposal: years and change queries in v2), [`CONTRACTS.md`](agent/CONTRACTS.md) (binding interfaces), [`experiment-log.md`](agent/experiment-log.md) (every change to the loop and what it did to the benchmark: precision, recall, time, cost) | you work on the agent, its tools or `/app2` |
| [`agent/massachusetts-dev.md`](agent/massachusetts-dev.md) | building the Massachusetts agent together (Linus + Nic, 28 Nov 2026): access, where the code and MassGIS data are, merge-to-main workflow with dev auto-deploy, rules | you work on the Massachusetts agent, or onboard someone to it |
| [`handover/ma-assessor-nic.md`](handover/ma-assessor-nic.md) | **assessor mode: intro, test guide and handover** (29 Nov 2026, for Nic and his agent): what it does, how good it is, a blind test you can run, where everything is, how to keep building | you want to test or build assessor mode |
| [`handover/`](handover/) | handover for an overnight Claude Code session on the Massachusetts property-change tool (29 Nov 2026): [`ma-overnight-01-setup.md`](handover/ma-overnight-01-setup.md) (context, AWS login, Anthropic key, rules), [`ma-overnight-02-goal.md`](handover/ma-overnight-02-goal.md) (the `/goal` prompt, under 4,000 characters), [`ma-overnight-03-brief.md`](handover/ma-overnight-03-brief.md) (the full brief behind it). Result: [`ma-overnight-report.md`](handover/ma-overnight-report.md) (morning report), [`../experiments/ma-assessor/EVALUATION.md`](../experiments/ma-assessor/EVALUATION.md) (numbers), [`assessor/CONTRACT.md`](assessor/CONTRACT.md) (data and API) | you start or continue that session |
| [`testing.md`](testing.md) | testing and CI, and the MS4 test documentation (deliverable 5): the strategy, the tools, the tests by type and component, every suite and how to run it locally (`make ci-local`), coverage, what GitHub Actions runs and when, the 2,000-minute budget and the ways to stretch it | you push code, change a workflow, or CI fails without running |
| [`api-keys.md`](api-keys.md) | API keys and the agent API (1.3.12): one key per account, the $2 hard limit, how to call the agent with curl, the answer's JSON | you want to call Earthgrep from code, or work on keys or spend |
| [`experiments.md`](experiments.md) | plain-language write-up of Experiments 1–5 (14–18 Oct): what we tested on GCP and what came out | you are new and want the current state of the research |
| [`decisions.md`](decisions.md) | numbered decisions with evidence: D1–D18 before MS2 (D16–D18 are the probe decisions of tests 9–13), D21 accounts, D22 New England first for multiyear search (27 Oct), D23–D33 search agent v2; D12 (20 m) was superseded by the 40 m MS2 build, whose decisions are in [`ms2/ground-truth.md`](ms2/ground-truth.md) section 15 | before changing design, or to find out why something is the way it is |
| [`multiyear-change-store.md`](multiyear-change-store.md) | multi-year search for the product (4 Nov 2026): the change store (whole history of changed cells on the search box NVMe), the storage test, phases | you work on change queries, the year slider or the change store build |
| [`hot-cold-tiers.md`](hot-cold-tiers.md) | hot/cold tiers (26 Nov 2026): the US and Europe on the search box NVMe, Canada and Latin America read from S3 on demand; sync scripts, sources, the switch to the 2025 recluster | you change what lives on the NVMe, the sync scripts or the S3 sources |
| [`multiyear-new-england.md`](multiyear-new-england.md) | plan for searching any year 2017–2025 and change queries, on New England first (D22): scope, steps, evaluation against dated USPVDB solar farms | you work on years, change queries or the MS3 plan |
| [`imagery.md`](imagery.md) | imagery sources (NAIP, Sentinel-2, national orthophotos, CBERS-4A), their licences, and the router that picks one per point | before touching imagery or adding a source |
| [`meetings/`](meetings/) | notes from meetings with the teaching staff | before the next TF meeting |

## Reference (still maintained, partly out of date)

| doc | what it is | status |
|---|---|---|
| [`CONTEXT.md`](CONTEXT.md) | shared spec for coding agents: data specs, architecture, conventions, evaluation, open decisions | maintained; where it disagrees with `decisions.md`, the later decision wins |
| [`feasibility.md`](feasibility.md) | feasibility tests 1–8 (22 Sep – 13 Oct), each number tied to a coordinate | maintained; tests 9–13 are in open PR #9 |
| [`reports/`](reports/) | full write-ups of tests 4–8 (`.html` for 4–6, `.md` for 7–8) | maintained; the two large PDFs are in the bucket, see [`archive/README.md`](archive/README.md) |
| [`resources.md`](resources.md) | data sources, planned compute, tooling and prior work (moved out of the root README) | data table current; compute plan from Sep 2026 |
| [`milestones/ms1/`](milestones/ms1/) | MS1 proposal: submitted PDF (the scope reference, D8), HTML source, `build.sh`, change notes | submitted 29 Sep |

## Historical (kept for the record, superseded)

| doc | what it was | superseded by |
|---|---|---|
| [`speed-plan.md`](speed-plan.md) | 24 Sep plan to get from 1 h laptop runs to second-scale queries | Experiments 1–5 ([`experiments.md`](experiments.md)) and D12 |
| [`archive/project-description.md`](archive/project-description.md) | first narrative description of Earthgrep (Sep 2026) | root `README.md`, `CONTEXT.md` and the MS1 proposal |
| [`archive/ideas-shortlist.md`](archive/ideas-shortlist.md) | the 11 project ideas we picked from (10 Sep) | the MS1 proposal |

`speed-plan.md` stays at the top level for now because frozen experiment READMEs link to it; it moves to `archive/` in a later pass.
