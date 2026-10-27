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
| `keys.py` | Cloudflare/keys | Anthropic and Cloudflare secrets (not `secrets.py`: that name hides Python's `secrets`) |

`__main__.py` imports every file that exists and exports the fixed interface: `vpc_id`, `subnet_id`, `sg_app`,
`sg_search`, `sg_data`, `data_bucket`, `ops_bucket`, `profile_app`, `profile_search`, `profile_data`, `search_ip`,
`data_ip`. Other files may import the base modules directly (`from network import subnet, sg_app`).

## Network and access

No NAT and no inbound rule from the internet: every box has a public IPv4 for outgoing traffic only. Shell access is
SSM Session Manager (`aws ssm start-session --target <instance-id>`). Inside the VPC: search gate 9200 from `eg-app`;
Postgres 5432 and Redis 6379 from `eg-app`. Fixed IPs: search 10.40.1.10, data 10.40.1.11, app 10.40.1.21/.22.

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
