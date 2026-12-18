# AWS shutdown, December 2026: what was there and how to bring it back

Written 18 Dec 2026 (Boston time), before anything was stopped. Account `094028239533`, region `us-west-2`, zone
`us-west-2b`. The course project is done. All AWS spending is switched off until a cheap public version is built
(under $50 a month). Nothing in this file is secret: secrets appear by name only.

Spending before the shutdown: about $48 a day, so about $1,440 a month (Cost Explorer, 11 to 17 Dec, rough).

## What ran where

| Box | Id | Type | Private IP | Pulumi name | Runs |
|---|---|---|---|---|---|
| eg-app-1 | `i-0aba044b7142d5364` | m7i.large, Ubuntu 24.04 | 10.40.1.21 | `eg-app-1` | k3s server, pods of `eg-app` and `eg-dev`, cloudflared |
| eg-app-2 | `i-0d9ca390b34a4708e` | m7i.large, Ubuntu 24.04 | 10.40.1.22 | `eg-app-2` | k3s agent, the same pods, cloudflared |
| eg-search | `i-032e0b70168c94e89` | im4gn.2xlarge (ARM) | 10.40.1.12 | `eg-search-arm` | search service and token gate (:9200), index on the NVMe |
| eg-data | `i-020e2d328aaa680f5` | r7i.xlarge | 10.40.1.11 | `eg-data` | Postgres 16 (:5432), Redis 7.4 (:6379), OSM Postgres 18 (:5433), Grafana and its collector (:3300), ops runner |

Private IPs are fixed and survive a stop. Public IPs are automatic and change at every start; nothing depends on them.

At the shutdown both stacks ran on Kubernetes (`/opt/earthgrep/{app,dev}/RUNTIME` = `k8s`):

- app.earthgrep.com: release `v2026.12.14` = `bfdc49d`
- dev.earthgrep.com: `7647752`

### Disks

| Volume | Id | Size | Mount | Goes with the box? |
|---|---|---|---|---|
| eg-data | `vol-042a93045730fa702` | 1,024 GB gp3 (10 GB used) | `/data` on eg-data: app and dev Postgres, Redis | no, kept (protected in Pulumi) |
| eg-osm-20261201T0300Z | `vol-063a2953086bc6e0a` | 650 GB gp3, 12,000 IOPS, 500 MB/s (424 GB used) | `/osm` on eg-data | no. Not in Pulumi: `osm-rebuild.sh` makes it |
| eg-data-root | `vol-0049c3176d574e794` | 40 GB gp3 | `/` | yes, on terminate |
| eg-app-1, eg-app-2 | `vol-08648a301adbb9a13`, `vol-04af23c95f5c17edf` | 60 GB gp3 each | `/` | yes, on terminate |
| eg-search-root | `vol-0c6c5a04c08539b4d` | 100 GB gp3 | `/` | yes, on terminate |
| search NVMe | instance store | 3.75 TB | `/mnt/index` | **empties at every stop** |

Checked on 18 Dec: every file on the search NVMe (15,896 files, 3.1 TB) is also in S3 with the same name and size,
except 8 `manifest.json` files that `index-sync.sh` rebuilds and two marker files. The list is in the ops bucket at
`logs/search/nvme-files-20261218.txt`.

### Other resources

- Network: VPC `vpc-013d72d7c383d1e7c` (10.40.0.0/16), subnet `subnet-08ed001dac3018af6`, internet gateway
  `igw-07e3fc4d697a7e9da`, S3 gateway endpoint `vpce-001e8ab7a59b51265`. No NAT, no load balancer, no Elastic IP. Free.
- Security groups: `eg-app`, `eg-search`, `eg-data`, `eg-research`, `eg-osm-build`, `eg-lab`, `eg-history-build`.
- Snapshots: DLM policy `policy-02e470206ad231356` (Pulumi `eg-daily-snapshots`), daily, 7 kept, of `eg-data` only.
- SageMaker: pipelines `earthgrep-kmeans-nl-40m` and `earthgrep-kmeans-americas-europe-40m`, model package group
  `earthgrep-kmeans-nl-40m`. No endpoints, notebooks or running jobs.
- Schedule: EventBridge Scheduler `earthgrep-kmeans-nl-40m-yearly` (1 March, starts the first pipeline).
- Lambda: `eg-kmeans-serve` with a public function URL.
- Monitoring: 12 CloudWatch alarms `eg-monitoring-*`, SNS topic `eg-monitoring-alerts`, EventBridge rule
  `eg-monitoring-guardduty-21ec24f`, GuardDuty detector, CloudTrail trail `eg-monitoring-audit`, log group
  `/earthgrep/monitoring/health`, SSM association `eg-cloudwatch-agent`.
- KMS keys: `alias/earthgrep-pulumi` (**needed to read the Pulumi state: never delete it**) and the key of the SNS topic.
- SES: the `earthgrep.com` identity (password reset mail).
- Budget: `earthgrep-monthly-3000`.

### Pulumi

State: `s3://earthgrep-pulumi-094028239533-usw2`, secrets provider `alias/earthgrep-pulumi`. Three projects, stack `prod`:

| Project | Folder | Owns |
|---|---|---|
| `earthgrep` (143 resources) | `infra/aws` | network, data and ops buckets, the 4 boxes, `eg-data-volume`, `eg-daily-snapshots`, roles, secrets, teammate logins |
| `earthgrep-pipeline` (21) | `infra/aws/pipeline/stack` | pipeline bucket, roles, `kmeans-yearly`, `serve` (Lambda), W&B secret |
| `earthgrep-monitoring` (47) | `infra/aws/monitoring/stack` | alarms, topic, GuardDuty, trail, audit bucket, agent config |

Run Pulumi as in `infra/aws/README.md`, always with `AWS_PROFILE=earthgrep-mgmt AWS_REGION=us-west-2`.

## Where the data lives

Sizes of 18 Dec 2026, decimal GB.

### `earthgrep-data-094028239533-usw2`

| Prefix | Size | Class | What |
|---|---|---|---|
| `history/recluster/2025-v3/` | 2,026 GB | Standard | **the live 2025 index**, 40 m and 320 m, all 43 countries |
| `history/recluster/store-2025-v3/` | 4,565 GB | Standard | **the live change store**, 2017 to 2025 |
| `history/recluster/supp/` | 362 GB | Standard | 2017 to 2024 index of the countries added in November |
| `index/l40-2017` to `l40-2024` | 15,736 GB | Infrequent Access | older years at 40 m |
| `index/l320-2017` to `l320-2025` | 277 GB | Standard | every year at 320 m (2025 is replaced by `2025-v3`) |
| `history/recluster/2025-v1/`, `store-2025-v1/` | 55 GB | Standard | the first recluster trial, not served |
| `osm/` | 57 GB | Standard | merged OSM extract of 1 Dec, `regions.parquet`, build kits, energy data |
| `research/` | 85 GB | Standard | Anthony's work and the Massachusetts assessor work |
| `imagery/`, `lab/`, `history/share/` | under 1 GB | Standard | NAIP index, bench results, change summary |

`infra/aws/search/sources.env` names the prefixes that search reads. If a prefix moves, change that file.

### Other buckets

| Bucket | What |
|---|---|
| `earthgrep-ops-094028239533-usw2` | database dumps, logs, ops status. Hourly dumps expire after 7 days, daily dumps and logs after 90 days. **`backups/final/` has no expiry** |
| `earthgrep-pipeline-094028239533-usw2` | SageMaker code, models, results (2 GB) |
| `earthgrep-pulumi-094028239533-usw2` | Pulumi state |
| `earthgrep-audit-094028239533-us-west-2` | CloudTrail logs, 90 days |
| `earthgrep-test-094028239533-usw2` | old build test results (22 GB). **Its own rule deletes everything 60 days after upload, so from 25 Dec 2026** |

### Databases

- `earthgrep_app` and `earthgrep_dev` (users, chats, results), `earthgrep_monitoring`, and a small `osm` database:
  Postgres 16 on eg-data, files in `/data/pg`. Final dumps: ops bucket `backups/final/2026-12-18/`.
- OSM PostGIS: Postgres 18 on eg-data, files in `/osm/pgdata`. There is no dump. It can be rebuilt from public data with
  `infra/aws/osm/osm-rebuild.sh` (about 11 hours, about $15).
- Redis: the job queue and caches in `/data/redis`. Nothing in it is needed later.

### Secrets (Secrets Manager, names only)

- `earthgrep/shared/`: `ANTHROPIC_API_KEY`, `ANTHROPIC_API_KEY_FALLBACK`, `CLOUDFLARE_TUNNEL_TOKEN`,
  `GITHUB_DEPLOY_KEY_B64`, `POSTGRES_ADMIN_PASSWORD`, `REDIS_PASSWORD`, `SEARCH_INTERNAL_TOKEN`, `OSM_READER_PASSWORD`,
  `K3S_TOKEN`, `DATAFORSYNINGEN_TOKEN`, `MML_API_KEY`
- `earthgrep/app/` and `earthgrep/dev/`: `POSTGRES_PASSWORD`, `EARTHGREP_SESSION_SECRET`, `EARTHGREP_APP_PASSWORD_HASH`
- `earthgrep/lab-luka/`: `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `EARTHGREP_SESSION_SECRET`, `EARTHGREP_APP_PASSWORD_HASH`
- `earthgrep/pipeline/`: `WANDB_API_KEY`

## What the shutdown changes (Pulumi drift)

Nobody ran `pulumi up` or `destroy`. These were changed by hand, so the Pulumi state does not know:

- all 4 instances stopped
- the DLM policy `eg-daily-snapshots` and the schedule `kmeans-yearly` disabled
- the EventBridge rule `eg-monitoring-guardduty` disabled, and the actions of the 12 alarms switched off
- the Lambda `serve` blocked (reserved concurrency 0)
- on eg-data: `eg-osm-rebuild.timer` disabled
- new, outside Pulumi: the snapshot tagged `shutdown-2026-12` and the $30 budget

**Do not run an untargeted `pulumi up` while the system is off.** It can undo these changes. Preview first.

## How to bring everything back

This is the full system, at about $1,440 a month. It works as long as the instances and volumes still exist; see
"Result" below for what was deleted later.

1. `aws login --profile earthgrep-mgmt`, then `export AWS_PROFILE=earthgrep-mgmt AWS_REGION=us-west-2`.
2. Start the data box: `aws ec2 start-instances --instance-ids i-020e2d328aaa680f5`. Docker starts `pg`, `redis` and
   Grafana again. `eg-osm-pg` starts from systemd once `/osm` is mounted.
3. Start the search box: `aws ec2 start-instances --instance-ids i-032e0b70168c94e89`. It formats its empty NVMe,
   then `index-sync.service` and `history-sync.service` copy about 3 TB from S3. Until then the gate answers "loading".
   If data was moved to Glacier Deep Archive, restore it first (12 to 48 hours), or the copy fails.
4. `infra/aws/search/deploy.sh status` until the index is ready.
5. Start the App VMs: `aws ec2 start-instances --instance-ids i-0aba044b7142d5364 i-0d9ca390b34a4708e`. k3s starts the pods
   and cloudflared reconnects. `infra/aws/app/deploy.sh status` shows them. If app does not answer:
   `infra/aws/app/deploy.sh rollback v2026.12.14`.
6. Turn automation back on if you want it:
   - `aws dlm update-lifecycle-policy --policy-id policy-02e470206ad231356 --state ENABLED`
   - `aws events enable-rule --name eg-monitoring-guardduty-21ec24f`
   - `aws cloudwatch enable-alarm-actions --alarm-names ...`
   - `aws lambda delete-function-concurrency --function-name eg-kmeans-serve`
   - the yearly schedule: set it to `ENABLED` in the console
   - on eg-data: `systemctl enable --now eg-osm-rebuild.timer`. The timer is persistent: it **starts a rebuild at once**
     if it missed a month
   - the ops runner (automatic dev deploys): `infra/aws/ops/run.sh infra/aws/ops/ops-runner.sh`
7. Check the Anthropic keys: they expire or run out of credit. `infra/aws/app/deploy.sh keycheck`.

If a box is gone: `pulumi preview` in `infra/aws`, then a targeted `pulumi up` for that box. The search box and the App
VMs rebuild themselves from S3, Git and Secrets Manager. The data box needs its volume, or a new volume from the
`shutdown-2026-12` snapshot, or the final dumps:

```bash
pg_restore -U postgres -d earthgrep_app --clean --if-exists earthgrep_app.dump   # after globals.sql
```

## What the cheap public version must keep

Goal: under $50 a month, one small box, hot search for 1 or 2 European countries and a small cold area.

Must stay in S3 Standard, under `history/recluster/`:

| What | Size |
|---|---|
| `2025-v3/index/l40-2025/<build>/`: the chosen countries' `<CC>*` files and the shared files (`centroids.f32`, `manifest.json`, ...) | NL 1.9 GB, DK 1.9, CH 1.9, BE 1.4, AT 3.8, IE 3.1, LU 0.1. All 26 European countries: 223 GB |
| `2025-v3/index/l320-2025/<build>/` | 31 GB for everything |
| `store-2025-v3/store/` (only for change searches): the same countries and the shared files | NL 4.0 GB, DK 6.9, CH 1.9, BE 3.6, AT 7.9, IE 2.5, LU 0.3. All of Europe: 674 GB |
| the cold area: the same files for, say, a few small US states | a few GB |

Also keep: the final `earthgrep_app` dump, the `earthgrep/shared/` and `earthgrep/app/` secrets, the Pulumi state and its
KMS key, `osm/` (a small OSM database for two countries can be built from fresh Geofabrik extracts), `imagery/`, the
Cloudflare tunnel and DNS, and the SES identity.

Two changes the code needs: `src/common/earthgrep/data/hot_countries.txt` lists the hot countries, and the manifest lists
all 590 regions, so regions that are not in Standard must be hidden or removed from a trimmed manifest.

## Outside AWS

- Cloudflare: the tunnel `earthgrep-app` and the DNS records stay. app, dev and ops.earthgrep.com show a tunnel error
  while the VMs are off.
- earthgrep.com is a Cloudflare Pages site. It stays up and costs nothing.

## Result

To be filled in after the shutdown.
