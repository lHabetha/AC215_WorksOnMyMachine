# infra/aws: Earthgrep on AWS (Pulumi)

One Pulumi project (`earthgrep`), one stack (`prod`), in the Earthgrep Management Account `094028239533`, Oregon
(`us-west-2`), one zone (`us-west-2b`). Design and costs: the "Earthgrep on AWS: blueprint v2" doc. GCP (`infra/gcp`)
is retired.

| File | Owner thread | What |
|---|---|---|
| `common.py` | base | account, zone, fixed IPs, tags |
| `network.py` | base | VPC 10.40.0.0/16, subnet 10.40.1.0/24, internet gateway, S3 endpoint, security groups |
| `storage.py` | base | buckets `earthgrep-data-…` (index) and `earthgrep-ops-…` (backups/, traces/, logs/) |
| `iam.py` | base | roles and instance profiles `eg-app`, `eg-search`, `eg-data` |
| `data.py`, `search.py` | base | data box, search box (added in later PRs) |
| `app.py` | app/dev | App VMs |
| `research.py` | research VM | Anthony's research VM, its role `eg-research`, his Identity Center login (`research/README.md`) |
| `team.py` | monitoring | full-admin logins for teammates (role `eg-admin-<name>` + Identity Center user + entitlement); Nic Bohm |
| `keys.py` | Cloudflare/keys | Anthropic and Cloudflare secrets (not `secrets.py`: that name hides Python's `secrets`) |
| `osm.py` | OSM | OSM import VM role + security group, port 5433 on the data box, reader password; runbook `osm/README.md` |
| `pipeline/` | MS3 pipeline | separate Pulumi project `earthgrep-pipeline`: SageMaker k-means pipeline (bucket, role `eg-pipeline`, model registry, yearly schedule); runbook `pipeline/README.md` |

`__main__.py` imports every file that exists and exports the fixed interface: `vpc_id`, `subnet_id`, `sg_app`,
`sg_search`, `sg_data`, `data_bucket`, `ops_bucket`, `profile_app`, `profile_search`, `profile_data`, `search_ip`,
`data_ip`. Other files may import the base modules directly (`from network import subnet, sg_app`).

## Network and access

No NAT and no inbound rule from the internet: every box has a public IPv4 for outgoing traffic only. Shell access is
SSM Session Manager (`aws ssm start-session --target <instance-id>`). Inside the VPC: search gate 9200 from `eg-app`;
Postgres 5432 and Redis 6379 from `eg-app`. Fixed IPs: search 10.40.1.12 (ARM box since Dec 2026; 10.40.1.10 before), data 10.40.1.11, app 10.40.1.21/.22.

Secrets live in Secrets Manager as `earthgrep/<shared|app|dev>/<NAME>`; `eg-app` reads all three scopes, the search
and data boxes read `shared` only.

## Buckets

| Bucket | Layout | Lifecycle |
|---|---|---|
| `earthgrep-data-094028239533-usw2` | `index/l{40,320}-{year}/<build_id>/` | 40 m layers older than `currentYear` (config, default 2025) → Infrequent Access after 30 days |
| `earthgrep-ops-094028239533-usw2` (versioned) | `backups/postgres/{hourly,daily}/`, `traces/`, `logs/<box>/` | hourly dumps 7 days, daily 90 days, logs 90 days, traces → IA after 30 days |

Both block public access, enforce TLS and are `protect`ed in Pulumi (a `destroy` cannot delete them).

## Running it (on the Mac)

```bash
infra/aws/bootstrap.sh                      # once: state bucket + KMS key (done 26 Oct 2026)
source infra/aws/common.sh                  # refuses any account but 094028239533; sets PULUMI_BACKEND_URL
pulumi login "$PULUMI_BACKEND_URL"
cd infra/aws && pulumi stack select prod
pulumi preview
pulumi up
```

`aws login --profile earthgrep-mgmt` refreshes the console session (about once a day). Never use the default profile
(`cs2680-cli`, Linus's personal account); `Pulumi.prod.yaml` pins `aws:allowedAccountIds`.

## Long jobs: on the data box, never on the Mac

The Mac's `aws login` session expires within a day and the Mac may sleep: a copy of the 18 TB index died that way on
27 Oct. **Rule: any job longer than a few minutes runs on AWS with an instance role**, started and checked from the Mac:

```bash
infra/aws/ops/run.sh infra/aws/ops/copy-index.sh 2025   # world-build index -> data bucket (older 40 m years in IA)
infra/aws/ops/run.sh status copy-index                  # state + last log lines; full log in s3://<ops>/logs/data/jobs/
```

`run.sh` sends the script over SSM and runs it as a systemd unit `eg-job-<name>` on the data box (role `eg-data`: may
write `index/` in the data bucket and read `worldbuild/` in the test bucket). Big compute jobs (world builds) get their
own spot box with a role, as in `experiments/aws-320m`.

## Search box

`boot/search.sh` mounts the instance-store NVMe at `/mnt/index` (`nvme-mount.service`; Docker waits for it) and
`index-sync.service` copies the newest finished build of `l40-<currentYear>` and every `l320-<year>` from the data
bucket at every boot, then writes `/mnt/index/READY`. Layers only in S3 (older 40 m years) are read on demand by the
search service into `/mnt/index/.remote/` (`src/search/earthgrep_search/remote.py`).

```bash
infra/aws/search/deploy.sh            # search service at origin/main (or: deploy.sh <ref>), over SSM
infra/aws/search/deploy.sh status     # deployed commit, containers, index state, /health through the gate
```

The box clones the repo with the read-only deploy key `earthgrep/shared/GITHUB_DEPLOY_KEY_B64` (also used by the
App VMs) and runs `infra/compose/aws-search.yml`: search on `127.0.0.1:9201`, the token gate on `10.40.1.12:9200`.
