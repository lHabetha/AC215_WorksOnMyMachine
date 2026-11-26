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
| `search-health` | `infra/aws/app/search-health.sh`: the search box's /health (cold regions, S3 mirror) and two small test searches (cold CA-QB, hot US-RI) with their S3 stats; read only |

Not allowed here: `deploy.sh release` / `rollback` (app.earthgrep.com, and release pushes a git tag), Pulumi, IAM,
anything that deletes data. Those stay with Linus.

Results: `GET https://dev.earthgrep.com/api/v1/ops/status` with header `X-Ops-Token` (the token is in the project
files, `ops/ops-token`) or as an admin. It shows each step's state (`running`, `done`, `failed`, `refused`), times,
exit code and the last 40 log lines, redacted. Full logs: `s3://<ops>/logs/data/jobs/ops-<step>-*.log`.
