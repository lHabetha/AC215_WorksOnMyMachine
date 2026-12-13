# Ops steps

One file per step. When a file `go/<step>` is on `main`, the ops runner on the data box (`../ops-runner.sh`) runs its
first line ONCE, in name order, one step at a time, with the data box's instance role. Name steps so they sort in the
order they must run, e.g. `20261126-01-deploy-dev`. Deleting a file does not undo or stop a step; to run the same
command again, add a new file.

Allowed first lines (anything else is refused):

| Line | Runs |
|---|---|
| `deploy dev` / `deploy dev <40-char sha>` | `infra/aws/app/deploy.sh dev [sha]` (dev.earthgrep.com) |
| `deploy status` / `deploy refresh` / `deploy keycheck` | the same `deploy.sh` subcommands |
| `deploy k8s-install` / `deploy k8s-status` | k3s on the App VMs / its state |
| `deploy to-k8s dev` / `deploy to-compose dev` | move dev between compose and Kubernetes |
| `deploy k8s-scale api <1-8>` / `deploy k8s-scale agents <1-8 or auto>` | scale by hand |
| `confirm-email <dev or app> <name>-probe@earthgrep.local` | mark a probe test account's email as confirmed |
| `auto-dev off` / `auto-dev on` | pause / resume the automatic dev deploy (below); `on` deploys what changed meanwhile |
| `search-health` | `infra/aws/app/search-health.sh`: the search box's /health (cold regions, S3 mirror) and two small test searches (cold CA-QB, hot US-RI) with their S3 stats; read only |
| `energy-load <YYYY-MM>` | `../../osm/energy-load.sh`: builds the US energy tables from public EIA/USGS files, keeps the file in S3 and loads it into the live OSM database (new `energy_*` tables only; `docs/ms5/energy-capacity.md`) |
| `chat-report <dev or app> timings <1-4 words>` / `chat-report <dev or app> new <days> [page]` | `../chat-report.sh`: read only. `timings`: messages with all the words (last 30 days), seconds to the answer, cost and seconds per tool. `new`: every message of the accounts made in the last `<days>` days, with the tools the agent called (34 lines a page) |

**Automatic dev deploy (since 28 Nov 2026):** after the steps, the runner deploys the newest `main` to dev
(`deploy.sh dev <sha>`, step `auto-dev-<UTC time>-<sha>`) whenever `main` changed a file the dev stack is built from
(`DEV_PATHS` in `../ops-runner.sh`: `src`, `infra/compose`, `infra/k8s`, `infra/aws/app`, `pyproject.toml`,
`uv.lock`). So a plain `deploy dev` step is rarely needed now. A `deploy dev <sha>` step for a branch commit holds
only until the next merge: pause with `auto-dev off` first. Changes to `ops-runner.sh` itself load by themselves
(the runner replaces itself between steps if the new file passes `bash -n`). Local test: `bash ../test-ops-runner.sh`.

Not allowed here: `deploy.sh release` / `rollback` (app.earthgrep.com, and release pushes a git tag), Pulumi, IAM,
anything that deletes data. Those stay with Linus.

Results: `GET https://dev.earthgrep.com/api/v1/ops/status` with header `X-Ops-Token` (the token is in the project
files, `ops/ops-token`) or as an admin. It shows each step's state (`running`, `done`, `failed`, `refused`), times,
exit code and the last 40 log lines, redacted. Full logs: `s3://<ops>/logs/data/jobs/ops-<step>-*.log`.
