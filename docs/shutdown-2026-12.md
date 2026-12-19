# AWS shutdown, December 2026: what was there and how to bring it back

Account `094028239533`, region `us-west-2`, zone `us-west-2b`. The course project is done. On 18 Dec 2026 (Boston time) the
system was stopped, backed up, and then **deleted**: Linus decided that a rebuild is faster than a restore. Start with
"Result" and "How to build it again". The inventory below describes the system as it was **before** the shutdown.
Nothing in this file is secret: secrets appear by name only.

## Result

| Deleted for good | Was |
|---|---|
| 4 instances, 6 EBS volumes, 9 snapshots | eg-app-1, eg-app-2, eg-search, eg-data, the OSM database |
| `index/`, `history/recluster/`, `osm/` in the data bucket | 23.1 TB: all indexes, the change store, the OSM extract |
| `research/ma-night/`, `research/ma-opstest/`, everything in the test bucket | 93 GB |
| 12 alarms, the SNS topic, the GuardDuty alert rule | the alert KMS key is deleted on 17 Jan 2027 |

| Kept | Where |
|---|---|
| Final dumps of every database, checked with `pg_restore --list` and SHA-256 | ops bucket, `backups/final/2026-12-18/` (no expiry) |
| Anthony's labels and results, 14 GB | data bucket, `research/anthony/` |
| NAIP index, lab bench, change summary | data bucket, `imagery/`, `lab/`, `history/share/` |
| SageMaker models and code, 2 GB | pipeline bucket |
| 21 secrets | **SSM Parameter Store**, SecureString, `/earthgrep/<scope>/<NAME>` (free). The Secrets Manager copies can be restored until 17 Jan 2027. `earthgrep/app/EARTHGREP_APP_PASSWORD_HASH` never had a value |
| Pulumi state and `alias/earthgrep-pulumi` | never delete the key: the state cannot be read without it |
| Network, security groups, IAM roles, CloudTrail trail, SES identity, SageMaker pipelines, Lambda | free or cents |

Switched off, not deleted: the snapshot policy, the yearly k-means schedule, GuardDuty, and the Lambda (reserved
concurrency 0). New: the budget `earthgrep-shutdown-30` ($30 a month, this account only).

| Cost, rough | $ a month |
|---|---|
| Before | 1,440 |
| VMs stopped, everything kept | 575 |
| Now | under 2: the Pulumi KMS key 1.00, S3 about 0.55 |

Spending before the shutdown: about $48 a day, so about $1,440 a month (Cost Explorer, 11 to 17 Dec, rough).

## What ran where (before the shutdown)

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

## Where the data lived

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
- OSM PostGIS: Postgres 18 on eg-data, files in `/osm/pgdata`. It had no dump. It can be rebuilt from public data with
  `infra/aws/osm/osm-rebuild.sh` (about 11 hours, about $15).
- Redis: the job queue and caches in `/data/redis`. Nothing in it is needed later.

### Secrets (Secrets Manager, names only)

- `earthgrep/shared/`: `ANTHROPIC_API_KEY`, `ANTHROPIC_API_KEY_FALLBACK`, `CLOUDFLARE_TUNNEL_TOKEN`,
  `GITHUB_DEPLOY_KEY_B64`, `POSTGRES_ADMIN_PASSWORD`, `REDIS_PASSWORD`, `SEARCH_INTERNAL_TOKEN`, `OSM_READER_PASSWORD`,
  `K3S_TOKEN`, `DATAFORSYNINGEN_TOKEN`, `MML_API_KEY`
- `earthgrep/app/` and `earthgrep/dev/`: `POSTGRES_PASSWORD`, `EARTHGREP_SESSION_SECRET`, `EARTHGREP_APP_PASSWORD_HASH`
- `earthgrep/lab-luka/`: `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `EARTHGREP_SESSION_SECRET`, `EARTHGREP_APP_PASSWORD_HASH`
- `earthgrep/pipeline/`: `WANDB_API_KEY`

## Pulumi drift

Nobody ran `pulumi up` or `destroy`, so the state still lists the deleted instances, the data volume, the secrets, the alarms
and the topic. **Do not run an untargeted `pulumi up`:** it would create the whole old system again, at about $1,440 a
month. First run `pulumi refresh` (it drops what no longer exists), then change the program, then `pulumi preview`.

## How to build it again

The code is in this repository and the source data is public. Rough times and costs of the old full-size builds:

| Step | How | Old cost |
|---|---|---|
| Secrets | Scripts read Secrets Manager. Copy them back from Parameter Store, or change the scripts. Old names are blocked until 17 Jan 2027 unless restored with `aws secretsmanager restore-secret` | |
| 2025 index, 43 countries | `infra/aws/recluster/` (`docs/ms5/recluster.md`), from AlphaEarth on Source Cooperative | about 7 hours, $55 to 65 |
| Older years (2017 to 2024) | `experiments/aws-320m` | not measured |
| Change store | `infra/aws/recluster/32-store.sh`; needs the older years | $250 to 270 |
| OSM database | `infra/aws/osm/osm-rebuild.sh`; needs `osm/regions.parquet` (command in `infra/aws/osm/README.md`) | about 11 hours, $15 |
| Energy data | `infra/aws/osm/energy_fetch.sh`, `energy_build.py`, `energy-load.sh` | minutes |
| Boxes | `infra/aws` (Pulumi), then `search/deploy.sh` and `app/deploy.sh`; last release `v2026.12.14` | |
| Users and chats | `pg_restore` as below, after `globals.sql` | |

```bash
pg_restore -U postgres -d earthgrep_app --clean --if-exists earthgrep_app.dump
```

## Sizes for the cheap public version

Goal: under $50 a month, one small box, hot search for 1 or 2 European countries and a small cold area. A build for a few
countries only is a small part of the full one. Sizes in the deleted 2025 index, 40 m:

| | NL | DK | CH | BE | AT | IE | LU | 26 European countries | US | all 43 countries |
|---|---|---|---|---|---|---|---|---|---|---|
| Index, GB | 1.9 | 1.9 | 1.9 | 1.4 | 3.8 | 3.1 | 0.1 | 223 | 421 | 1,995 |
| Change store 2017 to 2025, GB | 4.0 | 6.9 | 1.9 | 3.6 | 7.9 | 2.5 | 0.3 | 674 | 1,547 | 4,565 |

The 320 m layer was 31 GB a year for all countries. `src/common/earthgrep/data/hot_countries.txt` lists the hot countries.

## Outside AWS

- Cloudflare: the tunnel `earthgrep-app` and the DNS records stay. app and dev.earthgrep.com show a tunnel error.
- earthgrep.com is a Cloudflare Pages site. It stays up and costs nothing. Its "Try now" button still links to
  app.earthgrep.com, on purpose.
