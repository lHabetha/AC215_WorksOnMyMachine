# AWS App VMs: the `app` and `dev` stacks

Two App VMs (eg-app-1 10.40.1.21, eg-app-2 10.40.1.22, m7i.large, us-west-2b). Each runs the same two compose
stacks side by side ([`infra/compose/aws-app.yml`](../../compose/aws-app.yml)) and one cloudflared connector
(`infra/compose/tunnel.yml`). Interfaces (IPs, ports, secret names, tags) are fixed in blueprint v2.

| Stack | Hostname | Loopback port | Runs | Postgres DB / role | Redis DB |
|---|---|---|---|---|---|
| `app` | app.earthgrep.com | 127.0.0.1:9000 | a release tag `vYYYY.MM.DD[.n]`; the "under development" page until the first release | `earthgrep_app` | 0 |
| `dev` | dev.earthgrep.com | 127.0.0.1:9001 | any commit, normally the newest `main` | `earthgrep_dev` | 1 |

Both stacks share the search box (10.40.1.12:9200) and the data box (10.40.1.11: Postgres, Redis). Each has its own
database, queue, session secret and password, so a dev job never runs on the app stack's workers and a dev login
never opens app. The password screen is the app's own (`src/api/earthgrep_api/session.py`), not Cloudflare.

## Creating the VMs

`infra/aws/app.py` (part of the one Pulumi program, `infra/aws/README.md`): two m7i.large, Ubuntu 24.04, 60 GB gp3,
IMDSv2, termination protection, security group `eg-app` (no inbound), instance profile `eg-app`, tag
`Role=earthgrep-app-vm`; plus the per-stack secrets (random `POSTGRES_PASSWORD`, `EARTHGREP_SESSION_SECRET`, empty
`EARTHGREP_APP_PASSWORD_HASH`) and the empty `earthgrep/shared/GITHUB_DEPLOY_KEY_B64` slot. About $157/month.

```bash
cd infra/aws && pulumi up                   # with the rest of the stack (README there)
infra/aws/app/deploy-key.sh                 # once: read-only deploy key -> Secrets Manager + GitHub; BEFORE the VMs boot
infra/aws/app/set-password.sh dev           # dev.earthgrep.com's password
```

First boot: [`vm/user-data.sh`](vm/user-data.sh) writes `/opt/earthgrep/vm.env`, installs git + AWS CLI v2, clones
the repo with the deploy key and installs the systemd unit `earthgrep-boot`, which runs [`vm/boot.sh`](vm/boot.sh) now
and at every boot: Docker, dev (newest main the first time, afterwards what it ran), app (its release or the
placeholder), then the tunnel (`infra/compose/tunnel.yml`). Logs: `/var/log/earthgrep/{user-data,boot}.log`.

## Kubernetes (k3s) over both VMs

MS5: one k3s cluster over eg-app-1 (server) and eg-app-2 (agent). The dev stack can run there instead of compose, on
the same port, database and secrets: [`infra/k8s/README.md`](../../k8s/README.md) has the design, the commands and the
test record. In short: `deploy.sh k8s-install` once, then `deploy.sh to-k8s dev` (and `to-compose dev` to go back);
after a release, `deploy.sh to-k8s app` moves app.earthgrep.com the same way (preview on 9010, then 9000).
After that, `deploy.sh dev`, `refresh`, `status` and `keycheck` work as before, and `k8s-status` / `k8s-scale` show
and scale the pods.

## On the VM

| Path | What |
|---|---|
| `/opt/earthgrep/vm.env` | non-secret settings from Pulumi: `AWS_REGION`, `EG_DATA_HOST`, `EG_SEARCH_HOST`, `EARTHGREP_STORE` |
| `/opt/earthgrep/{app,dev}/repo` | one checkout per stack, detached at the deployed commit |
| `/opt/earthgrep/{app,dev}/.env` | 0600, rewritten on every deploy from Secrets Manager (so a rotated secret applies on the next deploy) |
| `/opt/earthgrep/app/RELEASE`, `/opt/earthgrep/dev/DEPLOYED` | what the stack runs; boot redeploys exactly that |
| `/opt/earthgrep/tools`, `/opt/earthgrep/bin` | checkout the VM scripts come from (the commit last deployed to dev) and the installed scripts |

Compose projects are `eg-app` and `eg-dev`: `cd /opt/earthgrep/dev/repo && docker compose ps` (or `logs -f api`).

Secrets read (Secrets Manager, `earthgrep/<scope>/<NAME>`): per stack `POSTGRES_PASSWORD`, `EARTHGREP_SESSION_SECRET`,
`EARTHGREP_APP_PASSWORD_HASH` (empty = nobody can log in); shared `REDIS_PASSWORD`, `SEARCH_INTERNAL_TOKEN`,
`ANTHROPIC_API_KEY`, `ANTHROPIC_API_KEY_FALLBACK`, and `POSTGRES_ADMIN_PASSWORD` (only to create the stack's role,
[`vm/ensure-data-user.sh`](vm/ensure-data-user.sh)). Passwords that go into URLs are `[A-Za-z0-9]` only.

## From a laptop

Needs `aws login --profile earthgrep-mgmt`. Everything goes through SSM Run Command on every running VM tagged
`Role=earthgrep-app-vm`; there is no SSH and no open port.

```bash
infra/aws/app/deploy.sh dev                 # dev.earthgrep.com <- origin/main (or: deploy.sh dev <sha|branch>)
infra/aws/app/deploy.sh release             # tag the commit dev runs as vYYYY.MM.DD[.n], app.earthgrep.com <- that tag
infra/aws/app/deploy.sh rollback v2026.10.28 # app.earthgrep.com <- an earlier release
infra/aws/app/deploy.sh status              # what each stack runs on each VM, and its /health
infra/aws/app/deploy.sh refresh             # after a secret changed: both stacks re-read secrets, restart, same commit
infra/aws/app/deploy.sh keycheck            # Anthropic key each agents container has (last 4 chars) + API answer
infra/aws/app/set-password.sh dev           # new password for dev.earthgrep.com (stores only the argon2id hash)
aws ssm start-session --profile earthgrep-mgmt --target <instance-id>   # a shell, if ever needed
```

Releasing never rebuilds anything new: the app stack checks out the commit dev already runs, and Docker's build
cache makes its build a no-op. Roll back with `infra/aws/app/deploy.sh rollback <earlier tag>`.

Both stacks read the non-secret agent flags of [`dev.env`](dev.env) (v2 agent, $1 per-message stop, and so on). The app
stack then reads [`app.env`](app.env), whose lines win: today only `EARTHGREP_PUBLIC_URL` (mailed reset links point to
app.earthgrep.com). So a release behaves like dev did at that commit. A flag that must differ goes in `app.env`.

## Tested on the Mac (27 Oct 2026)

Fake data box (postgres:16 + redis:7 containers), fake `aws` returning secrets from files, `EG_ROOT` in a temp dir:
placeholder on :9000 (`/health` ok, page served); dev on :9001 with the real api + agents images (login 204 with the
right password, 401 with a wrong one, Redis keys only in db 1); release to a tag swaps the placeholder for the api on
:9000 (db 0, app password unset so 401); `--boot` redeploys both; roles can only connect to their own database.
