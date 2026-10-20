# infra/: the MS2 serving machines on GCP

Three VMs in `earthgrep-dev`, `us-central1-a`, created 20 Oct 2026 02:23 UTC. Everything here is scripted and
idempotent; the scripts use the gcloud configuration `earthgrep` and never the `default` one.

```
Browser ──HTTPS──> app.earthgrep.com (Cloudflare; Access e-mail PIN until the password gate works)
                      │ Cloudflare Tunnel "earthgrep-app" (outbound connections from both App VMs)
          ┌───────────┴───────────┐
   eg-app-1 (e2-standard-2)   eg-app-2 (e2-standard-2)        profile app: cloudflared, api :9000,
   cloudflared → api, whoami   cloudflared → api, whoami       agents, whoami (temporary)
          └───────────┬───────────┘
                      │ VPC only: tcp 6379, 5432, 9200 (firewall: tag eg-app → tag eg-core)
              eg-core (n2d-standard-8, 2×375 GB local NVMe RAID0 at /mnt/index)
              profile data:   redis :6379, postgres :5432, pg-backup (nightly → gs://…/backups/postgres/)
              profile search: search-gate :9200 (X-Internal-Token) → search, index :9100 (VM-local only)
```

## What runs where

| VM | Profiles | Services and ports | Reachable from |
|---|---|---|---|
| `eg-core` | `data`, `search` | redis 6379, postgres 5432, search-gate 9200: published on the internal IP only | App VMs (firewall + pg_hba + passwords + token) |
| | | index 9100, search 9201 (direct, no token): `127.0.0.1` only | the VM itself |
| `eg-app-1`, `eg-app-2` | `app` | api 9000 on `127.0.0.1`; agents, cloudflared, whoami unpublished | Cloudflare tunnel only (dashboard routes `http://api:9000`, `http://whoami:80`) |
| (later) `eg-worker-N` | `worker` | agents only | n/a |

Services find each other only through settings, never `localhost` across machines (`infra/compose/app.yml`):

| Setting | Value on the App VMs |
|---|---|
| `DATABASE_URL` | `postgresql://earthgrep:${POSTGRES_PASSWORD}@eg-core:5432/earthgrep` |
| `REDIS_URL` | `redis://:${REDIS_PASSWORD}@eg-core:6379/0` |
| `EARTHGREP_SHARD_MAP` | `{"US-*": "http://eg-core:9200"}` (send `X-Internal-Token: $SEARCH_INTERNAL_TOKEN`) |
| `EARTHGREP_SEARCH_URL` | `http://eg-core:9200` |
| `EARTHGREP_STORE`, `EARTHGREP_LAYER` | `gs://earthgrep-dev-layers`, `l40-2024` |
| On the Core VM | `EARTHGREP_INDEX_DIR=/mnt/index` |

`eg-core` is the VM's internal DNS name (`eg-core.us-central1-a.c.earthgrep-dev.internal`); set `EG_CORE_HOST` in
`.env` to override.

### The index on the Core VM

Local SSD is empty after every stop, so the startup script (`startup-core.sh`) runs at every boot:

1. assemble or create the RAID0 (`/dev/md/egindex`, ext4, `/mnt/index`, ~738 GB usable);
2. start redis, postgres, pg-backup and the search gate; the gate answers `/health` with
   `{"status": "degraded", "search": "loading"}` and everything else with 503 until step 4 is done;
3. copy the newest build (`gs://earthgrep-dev-layers/index/l40-2024/<build_id>/`, newest `manifest.json`, or the
   build pinned with `EARTHGREP_INDEX_BUILD`) to `/mnt/index/l40-2024/<build_id>/` and point
   `/mnt/index/l40-2024/current` at it;
4. check every file size against `manifest.json` and the sha256 of `centroids.f32`, DC, RI and MA; write
   `/mnt/index/READY` (= build id) and log the copy time to `/var/log/earthgrep/index-copy.jsonl`;
5. start index and search. Search reads the build from `$EARTHGREP_INDEX_DIR/$EARTHGREP_LAYER/current/`.

## Secrets

`/opt/earthgrep/.env` on each VM (root, mode 600, never in git). `.env.example` lists every name.

| Name | Where | Set by |
|---|---|---|
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `SEARCH_INTERNAL_TOKEN` | all VMs, same value | `infra/gcp/init-secrets.sh` (random, generated on eg-core, copied VM to VM) |
| `EARTHGREP_SESSION_SECRET` | App VMs, same value | `infra/gcp/init-secrets.sh` |
| `CLOUDFLARE_TUNNEL_TOKEN` | App VMs | a human: `infra/gcp/set-secret.sh CLOUDFLARE_TUNNEL_TOKEN` |
| `ANTHROPIC_API_KEY` | App VMs | a human: `infra/gcp/set-secret.sh ANTHROPIC_API_KEY`. Console workspace `earthgrep` (monthly spend cap). **The key expires 18 Nov 2026**: make a new one before then. |
| `EARTHGREP_APP_PASSWORD_HASH` | App VMs | a human: `infra/gcp/set-secret.sh EARTHGREP_APP_PASSWORD` (stores only the argon2id hash) |

`set-secret.sh` reads the value once, hidden, sends it over IAP SSH stdin to every App VM and restarts what
uses it. Nothing passes through argv, shell history, logs or git. On a VM, `sudo /opt/earthgrep/set-secret.sh
--status` lists which keys are set, without values.

## Deploying code

Each VM has its own read-only GitHub deploy key (`/root/.ssh/earthgrep_deploy`). There is no registry: the VM
pulls and builds.

```bash
infra/gcp/deploy.sh eg-app-1                # git pull of the VM's branch + docker compose build + up
infra/gcp/deploy.sh eg-app-2                # (do both App VMs; they must run the same code)
infra/gcp/deploy.sh eg-core ms2/search      # a pushed branch; it must contain infra/ (merge milestone2 into it)
infra/gcp/deploy.sh eg-app-1 --up           # no pull, no build: apply .env changes only
```

Requirements: the `earthgrep` gcloud configuration and IAP SSH rights in `earthgrep-dev`
(`roles/iap.tunnelResourceAccessor` and `roles/compute.instanceAdmin.v1`; Linus grants these). On a VM:
`sudo egc ps`, `sudo egc logs -f api` (= `docker compose` in `/opt/earthgrep/repo`).

For Alvin (api, agents): your containers get the settings above plus the secrets from `.env`. The tunnel routes
`app.earthgrep.com` → `http://api:9000`, so the api serves `/api/v1/*` and, for MS2, the built frontend. `agents`
is in both the `app` and `worker` profiles; replace its stub command with the worker.

For Anthony (index, search): the index is under `/mnt/index` (read-only mount). Search sits behind the gate, which
checks the token and passes it on, so search may check it as well. Keep `/health` on port 9200.

## Adding `eg-app-3`

```bash
infra/gcp/create.sh eg-app-3                     # same startup script; prints its deploy key on the serial port
# add the key in GitHub (repo → Settings → Deploy keys, read-only, title eg-app-3), then:
infra/gcp/deploy.sh eg-app-3 milestone2          # first deploy stops at "missing secrets": that is expected
infra/gcp/init-secrets.sh eg-app-3               # copy the shared secrets
infra/gcp/set-secret.sh CLOUDFLARE_TUNNEL_TOKEN eg-app-3   # and the other two human secrets
# let Postgres accept it: on eg-core set EG_APP_HOSTS=eg-app-1,eg-app-2,eg-app-3 in /opt/earthgrep/.env, then
infra/gcp/deploy.sh eg-core --up
```

The firewall already admits every VM tagged `eg-app`. Cloudflare spreads requests over all connected connectors.

## Firewall (VPC `default`)

| Rule | Allows |
|---|---|
| `eg-allow-iap-ssh` | tcp:22 from `35.235.240.0/20` (IAP) to all VMs |
| `eg-allow-app-to-core` | tcp 6379, 5432, 9200 from tag `eg-app` to tag `eg-core` |
| `default-allow-internal` (kept) | everything inside the VPC range `10.128.0.0/9` |
| `default-allow-icmp` (kept) | ping from anywhere |

`default-allow-ssh` and `default-allow-rdp` (both open to 0.0.0.0/0) were deleted on 20 Oct 2026. Use
`gcloud compute ssh VM --tunnel-through-iap`. Because `default-allow-internal` stays, the tag rule is not the only
guard: the bindings to the internal IP / `127.0.0.1`, `pg_hba.conf`, the passwords and the search token are.

## Service accounts

- `eg-core-sa`: `roles/storage.objectViewer` on the bucket, plus `roles/storage.objectCreator` limited by an IAM
  condition to `backups/` (create only, no overwrite or delete). Logging and monitoring writer.
- `eg-app-sa`: no storage role. Logging and monitoring writer.

## Costs (list prices, us-central1, on-demand)

| | $/h | $/day |
|---|---|---|
| `eg-core`: n2d-standard-8 0.338, 2×375 GB local SSD 0.082, 100 GB pd-balanced 0.014 | 0.435 | 10.43 |
| `eg-app-1`, `eg-app-2`: e2-standard-2 0.067 + 20 GB pd-balanced 0.003, each | 0.140 | 3.36 |
| 3 ephemeral external IPv4 addresses (outbound only) | 0.015 | 0.36 |
| **Total** | **≈ 0.59** | **≈ 14.2** |

Stopping the Core VM wipes the local SSDs. The next boot copies the index again in about 10 minutes, and Redis and
Postgres survive on the boot disk. Details and actual start times: `docs/ms2/costs-serving.md`.

## Files

```
docker-compose.yml          services + profiles (data, search, app, worker); plain `up` = the laptop stack
infra/compose/core.yml      Core VM overlay: ports on the internal IP, /mnt/index, search gate, pg_hba
infra/compose/app.yml       App VM overlay: settings pointing at eg-core, api on 127.0.0.1
infra/compose/laptop.yml    `make up`: everything (but the tunnel) on one machine with data/sample
infra/pg-backup/            nightly pg_dump → gs://earthgrep-dev-layers/backups/postgres/
infra/gcp/config.sh         names (project, zone, VMs, service accounts)
infra/gcp/iam.sh            service accounts + bucket bindings
infra/gcp/firewall.sh       IAP SSH + App → Core rules; deletes open default ssh/rdp rules
infra/gcp/create.sh         VMs (+ refreshes startup scripts of existing ones)
infra/gcp/startup-*.sh      boot scripts (prefixed with vm/common.sh)
infra/gcp/deploy.sh         git pull + build + up on one VM
infra/gcp/init-secrets.sh   generate + distribute the shared random secrets
infra/gcp/set-secret.sh     a human types one secret, it lands on every App VM
infra/gcp/destroy.sh        PRINTS the delete commands; never runs them
infra/gcp/vm/               scripts that run on the VMs (deploy-vm.sh, set-secret.sh, common.sh)
```

Later milestones: Cloud Run / GKE (MS3–MS5) replace these VMs. Keep `docker-compose.yml` profiles as the source of
truth for which service runs where.
