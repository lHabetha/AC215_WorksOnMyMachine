# infra/: the MS2 serving machines on GCP

> **Retired.** This page and `infra/gcp/` describe the MS2 setup on GCP. GCP was deleted on 26 Oct 2026. Earthgrep now
> runs on AWS: [`infra/aws/README.md`](aws/README.md). The current state is in [`docs/ms3/README.md`](../docs/ms3/README.md).

Three VMs in `earthgrep-dev`, `us-central1-a`, created 20 Oct 2026 02:23 UTC, plus the Geo VM `eg-geo` (PostGIS with
US OpenStreetMap, created 06:30 UTC; [docs/ms2/geo.md](../docs/ms2/geo.md)). Everything here is scripted and
idempotent; the scripts use the gcloud configuration `earthgrep` and never the `default` one.

```
Browser ──HTTPS──> app.earthgrep.com (Cloudflare; no Access, the API's shared-password gate)
                      │ Cloudflare Tunnel "earthgrep-app" (outbound connections from both App VMs)
          ┌───────────┴───────────┐
   eg-app-1 (e2-standard-2)   eg-app-2 (e2-standard-2)        profile app: cloudflared, api :9000,
   cloudflared → api           cloudflared → api               agents
          └───────────┬───────────┘
                      │ VPC only: tcp 6379, 5432, 9200 (firewall: tag eg-app → tag eg-core)
              eg-core (n2d-standard-8, 2×375 GB local NVMe RAID0 at /mnt/index)
              profile data:   redis :6379, postgres :5432, pg-backup (nightly → gs://…/backups/postgres/)
              profile search: search-gate :9200 (X-Internal-Token) → search :9201 (VM-local only)

   App VMs ──VPC only: tcp 5432 (firewall: tag eg-app → tag eg-geo), role osm_reader──> eg-geo (n2d-standard-8,
   500 GB pd-ssd eg-geo-data at /mnt/geo), profile geo: postgis :5432 (osm_find of both App VMs since 20 Oct)
```

## Live state (20 Oct 2026, 21:40 UTC, MS2 final)

| VM | Branch @ commit | Health | Notes |
|---|---|---|---|
| `eg-core` | `milestone2` @ `500c56f` (#24; later merges touched only agent, frontend and docs) | search `ok`, build `aef-v1-2024-l40-k65536-20261019T2342Z` | redis, postgres, pg-backup, search-gate, search, index (legacy, health only) |
| `eg-app-1` | `milestone2` @ `3b0a099` (#28) | `/api/v1/health` ok, version `3b0a099` | serves the built web app (`src/frontend`): password screen at `/`, app at `/app`; `EARTHGREP_OSM_BACKEND=postgis` |
| `eg-app-2` | `milestone2` @ `3b0a099` | same | same |
| `eg-geo` | `ms2/geo` (PostGIS, all US OSM) | answers `osm_find` from both App VMs (`connect-geo.sh` smoke: 359 golf courses in MA, 286/311 ms) | rollback: `infra/gcp/connect-geo.sh --rollback` |

Imagery: direct NAIP COG reads ([docs/ms2/imagery.md](../docs/ms2/imagery.md)). Hostnames: `app.earthgrep.com` (app +
API, password gate); `dev.earthgrep.com` is gone (no DNS); `earthgrep.com`/`www` serve the Cloudflare Pages
landing page (`earthgrep-site/`, outside this repo) with a "Try now" link to `app.earthgrep.com`. Integration log: [docs/ms2/integration.md](../docs/ms2/integration.md).

## What runs where

| VM | Profiles | Services and ports | Reachable from |
|---|---|---|---|
| `eg-core` | `data`, `search` | redis 6379, postgres 5432, search-gate 9200: published on the internal IP only | App VMs (firewall + pg_hba + passwords + token) |
| | | search 9201 (direct, no token): `127.0.0.1` only | the VM itself |
| `eg-app-1`, `eg-app-2` | `app` | api 9000 on `127.0.0.1`; agents, cloudflared unpublished | Cloudflare tunnel only (dashboard route `http://api:9000`) |
| `eg-geo` | `geo` | postgis 5432 on the internal IP and `127.0.0.1` | App VMs as `osm_reader` (firewall + pg_hba + password); `osm_admin` only on the VM |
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
5. start search. Search reads the build from `$EARTHGREP_INDEX_DIR/$EARTHGREP_LAYER/current/`.

After an in-guest reboot the local SSD keeps its data. udev re-assembles the array (as `/dev/md/egindex_0`), the
script mounts it, sees that `READY` matches the newest build and skips the copy. Search was healthy again about 50 s
after boot (`docs/ms2/logs/infra-reboot.txt`). After a **stop/start** the SSDs are empty and steps 1–5 run in
full, about 10 minutes. Docker restarts redis and postgres on its own; their data is on the boot disk.

## Cloudflare tunnel and hostnames

Tunnel `earthgrep-app` (ID `15f0ba19-70c9-48a6-b8f6-e5652539b19e`) is managed remotely from the Cloudflare dashboard.
Both App VMs run a connector with the same token (2 replicas, 4 connections each to Chicago edges). Published
application routes, in this order:

| # | Hostname | Path | Service | Protection |
|---|---|---|---|---|
| 1 | `app.earthgrep.com` | `^/whoami` | `http://whoami:80` | service removed after MS2; delete the route (step 4 below) |
| 2 | `app.earthgrep.com` | (none) | `http://api:9000` | the API's password gate (no Cloudflare Access since 20 Oct 2026) |
| ~~3~~ | ~~`dev.earthgrep.com`~~ | `^/whoami` | `http://whoami:80` | deleted 20 Oct 2026 (no DNS answer at 18:05 UTC) |
| ~~4~~ | ~~`dev.earthgrep.com`~~ | (none) | `http://api:9000` | deleted 20 Oct 2026 |
| next | `earthgrep.com`, `www.earthgrep.com` | (none) | `http://api:9000` | planned (Linus, dashboard): replaces the Cloudflare Pages landing page with the app |

- Cloudflare does not spread requests evenly over the replicas: it kept sending every request to one connector
  (`eg-app-2`) and fails over to the other within seconds when that one stops (`docs/ms2/logs/infra-failover.txt`).
- **`app.earthgrep.com` has no Cloudflare Access** (removed 20 Oct 2026, checked 07:18 UTC): it reaches the API directly and
  the API's shared-password session (`docs/ms2/agent.md`) is the gate. Checked: `docs/ms2/logs/agent-app-check.txt`.
- **`dev.earthgrep.com` was a temporary open hostname** (added 20 Oct 2026, ~00:15 ET; the proofs in
  `docs/ms2/logs/infra-*.txt` and the first agent runs used it). A Cloudflare Zero Trust
  outage blocked logging in through Access on `app.` and editing its policy. It exposes only what the tunnel routes:
  the api and whoami on the App VMs. Search on `eg-core` still requires the internal token; the api's stub `/search`
  gets a 401 from the gate (`docs/ms2/logs/infra-ports.txt`).
  - **Remove it** after MS2 or once the api password gate is live: in the tunnel delete routes 3 and 4, then in
    DNS delete the `dev` CNAME (it points at `<tunnel-id>.cfargotunnel.com`).
  - **While `dev.` is open, do not set `ANTHROPIC_API_KEY` on the VMs** (anyone could spend the key through the
    agents).
- Cloudflare reported "DNS record could not be created automatically" for routes 2 and 4. Both names resolve
  anyway, because the first route of each hostname created the CNAME.

Remaining steps (Linus, in the Cloudflare dashboard):

1. ~~Access app for `app.earthgrep.com`~~: replaced by the API's password gate (Access removed, 20 Oct 2026).
2. ~~Password and key~~: done 20 Oct 2026 (`EARTHGREP_APP_PASSWORD_HASH` and `ANTHROPIC_API_KEY` set on both App VMs).
3. ~~Remove `dev.earthgrep.com`~~: done (20 Oct 2026).
4. Delete route 1 (`^/whoami`). The `whoami` service itself was removed from `docker-compose.yml` after MS2.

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

Requirements: the `earthgrep` gcloud configuration and IAP SSH rights in `earthgrep-dev`. **For MS2 only Linus
deploys**; teammates have no access to the VMs. On a VM:
`sudo egc ps`, `sudo egc logs -f api` (= `docker compose` in `/opt/earthgrep/repo`).

For Alvin (api, agents): your containers get the settings above plus the secrets from `.env`. The tunnel routes
`app.earthgrep.com` → `http://api:9000`, so the api serves `/api/v1/*` and, for MS2, the built frontend. `agents`
is in both the `app` and `worker` profiles; replace its stub command with the worker.

For Anthony (index, search): the index is under `/mnt/index` (read-only mount). Search sits behind the gate, which
checks the token and passes it on, so search may check it as well. Keep `/health` on port 9200. The VM has 32 GB RAM,
so the 385 GB index is read from the local SSD RAID (read speed not yet measured on this VM), not held in memory.

## From a laptop

- The `infra/gcp` scripts are bash: run them as `infra/gcp/x.sh` or `bash infra/gcp/x.sh`. Don't `source config.sh`
  from zsh, because it locates its directory through `BASH_SOURCE`.
- `config.sh` makes gcloud try IPv4 first (`infra/gcp/ipv4/sitecustomize.py`). On the team's network IPv6 to Google
  is black-holed: without this the IAP SSH tunnel fails ("Error during local connection to [stdin]") and every API
  call stalls ~75 s. Set `EG_GCLOUD_IPV6_FIRST=1` to switch it off.

### Giving a teammate deploy access later (not granted yet)

Use OS Login, not SSH keys in project metadata, which would need the much broader `compute.instanceAdmin.v1`.
OS Login is currently **off** (no `enable-oslogin` metadata; SSH uses metadata keys).

1. Turn it on for the serving VMs:
   `gcloud compute instances add-metadata eg-core eg-app-1 eg-app-2 --zone us-central1-a --metadata enable-oslogin=TRUE`.
   Owners keep access; their role includes OS Login admin.
2. Per teammate (`user:NAME@…`), project-level roles:
   - `roles/iap.tunnelResourceAccessor` (IAP TCP forwarding to port 22);
   - `roles/compute.osAdminLogin` (log in with sudo, which `deploy.sh` needs; `roles/compute.osLogin` is read-only
     use without sudo);
   - `roles/compute.viewer` (`gcloud compute ssh` looks the VM up).
3. `roles/iam.serviceAccountUser` on `eg-core-sa` and `eg-app-sa`. OS Login requires it for VMs that run as a
   service account.

`osAdminLogin` means root on the VM, and so read access to `/opt/earthgrep/.env` (all secrets). Grant it only to
people who may see those.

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
| `eg-allow-app-to-geo` | tcp 5432 from tag `eg-app` to tag `eg-geo` |
| `default-allow-internal` (kept) | everything inside the VPC range `10.128.0.0/9` |

`default-allow-ssh` and `default-allow-rdp` (both open to 0.0.0.0/0) were deleted on 20 Oct 2026, and
`default-allow-icmp` (ping from anywhere) a few hours later. Nothing from the internet reaches the VMs except IAP SSH.
Use
`gcloud compute ssh VM --tunnel-through-iap`. Because `default-allow-internal` stays, the tag rule is not the only
guard: the bindings to the internal IP / `127.0.0.1`, `pg_hba.conf`, the passwords and the search token are.

## Service accounts

- `eg-core-sa`: `roles/storage.objectViewer` on the bucket, plus `roles/storage.objectCreator` limited by an IAM
  condition to `backups/` (create only, no overwrite or delete). Logging and monitoring writer.
- `eg-app-sa`: no storage role. Logging and monitoring writer.
- `eg-geo-sa`: `roles/storage.objectViewer` on the bucket, plus `roles/storage.objectCreator` limited to `osm/` (the
  extract + manifest). Logging and monitoring writer.

## Costs (list prices, us-central1, on-demand)

| | $/h | $/day |
|---|---|---|
| `eg-core`: n2d-standard-8 0.338, 2×375 GB local SSD 0.082, 100 GB pd-balanced 0.014 | 0.435 | 10.43 |
| `eg-app-1`, `eg-app-2`: e2-standard-2 0.067 + 20 GB pd-balanced 0.003, each | 0.140 | 3.36 |
| 3 ephemeral external IPv4 addresses (outbound only) | 0.015 | 0.36 |
| **Total serving (Core + 2 App)** | **≈ 0.59** | **≈ 14.2** |
| `eg-geo`: n2d-standard-8 0.338, 500 GB pd-ssd 0.116, 50 GB pd-balanced 0.007, external IPv4 0.005 | 0.466 | 11.2 |
| **Total with eg-geo** | **≈ 1.06** | **≈ 25.4** |

Stopping the Core VM wipes the local SSDs. The next boot copies the index again in about 10 minutes, and Redis and
Postgres survive on the boot disk. Details and actual start times: `docs/ms2/costs-serving.md`.

## Files

```
docker-compose.yml          services + profiles (data, search, app, worker); plain `up` = the laptop stack
infra/compose/core.yml      Core VM overlay: ports on the internal IP, /mnt/index, search gate, pg_hba
infra/compose/app.yml       App VM overlay: settings pointing at eg-core, api on 127.0.0.1
infra/compose/laptop.yml    `make up`: everything (but the tunnel) on one machine, fake agent + fake search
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
infra/gcp/connect-geo.sh    App VMs → eg-geo PostGIS (EARTHGREP_OSM_DSN/BACKEND, redeploy, smoke) and --rollback
infra/compose/geo.yml       Geo VM overlay: PostGIS data on /mnt/geo/pg, ports on the internal IP, pg_hba
infra/geo/                  OpenStreetMap import (import.sh, flex style, SQL, osm-tools image) and checks
infra/gcp/vm/               scripts that run on the VMs (deploy-vm.sh, set-secret.sh, common.sh)
```

Later milestones: Cloud Run / GKE (MS3–MS5) replace these VMs. Keep `docker-compose.yml` profiles as the source of
truth for which service runs where.

## The Geo VM (`eg-geo`)

```bash
infra/gcp/iam.sh && infra/gcp/firewall.sh      # eg-geo-sa, eg-allow-app-to-geo (idempotent)
infra/gcp/create.sh eg-geo                     # VM + data disk eg-geo-data (pd-ssd 500 GB; EG_GEO_DISK_* to change)
# add the printed deploy key in GitHub (read-only, title eg-geo), then
infra/gcp/deploy.sh eg-geo ms2/geo             # PostGIS up, passwords generated on the VM, pg_hba from APP_VM_IPS
# on the VM: the US import (~… h), then the checks
sudo systemd-run --unit eg-osm-import --collect /opt/earthgrep/repo/infra/geo/import.sh
sudo /opt/earthgrep/repo/infra/geo/verify.sh
infra/gcp/connect-geo.sh <branch>              # later: App VMs read OSM from eg-geo (--rollback undoes it)
```

The data disk is formatted only when it has no filesystem and is mounted by UUID with `nofail`; it is not deleted
with the VM (`auto-delete=no`). Stopping eg-geo keeps everything. Details, numbers and the update path:
[docs/ms2/geo.md](../docs/ms2/geo.md).
