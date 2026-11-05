# Monitoring implementation and validation, 5 November 2026

## Authorized implementation, afternoon update

Nic authorized implementation with a 50-minute limit starting 18:35:30 UTC. The working branch remains
`nic/monitoring-dashboard`. It was initially uncommitted and unpushed; Nic subsequently authorized publishing
the review branch and a draft PR, without merging or deploying through GitHub. Before publication it was
fast-forwarded to main `20f5fa1e0fcce15551ec4bb20f2a46b0e3d17d52`, with no overlap. The implementation baseline was
`41816e162c17a34b2a8bd1510079c9064e1372d0` with the monitoring edits preserved.

### Live changes verified

- **Separate infrastructure state:** `earthgrep-monitoring/prod`, in the existing S3 state backend. Its entrypoint is
  `infra/aws/monitoring/stack/`; the main `earthgrep/prod` entrypoint and tracked production configuration remain
  unchanged. Deployment created 38 AWS resources plus the stack, with zero existing updates, replacements or deletes.
  A subsequent full refreshed preview reported 39 unchanged and zero pending changes.
- CloudTrail is multi-region, management-event-only and delivered its first log at 18:48:52 UTC. GuardDuty is enabled
  in us-west-2 with optional protection plans and automatic agent installation disabled. Twelve bounded host alarms,
  encrypted SNS, an isolated audit bucket, sanitized health-log group and restricted read role were provisioned.
  SNS has no subscribers: external notification delivery is not enabled or claimed.
- **Restricted database access:** concurrent indexes and sanitized monitoring views were installed only in
  `earthgrep_dev`; the separate `earthgrep_monitoring` database contains the collector cache. The inspected
  `earthgrep_app` database lacks application tables and was not migrated or populated. Live datasource provisioning
  therefore enables dev only.
- The first view installation safely rolled back because stock PostGIS metadata has PUBLIC SELECT grants. The guard
  was corrected to permit SELECT only on three actual PostGIS extension-owned reference objects, verified through
  `pg_depend`; an unrelated table with the same name still fails the guard. The three concurrent indexes were already
  valid and ready. The repaired installation then succeeded.
- Actual reader login can query sanitized views with a 2-second timeout, cannot SELECT raw messages, cannot SET ROLE
  postgres and cannot write views. The separate cache writer cannot read application tables. A live aggregate query
  completed in 4.293 ms with the new ledger index. No application rows, application role grants or application
  migrations were changed.
- Host headroom and internal service health were checked. Both app VMs returned HTTP 200 from `/health` and
  `/api/v1/health`; app and agent containers retained their 23-hour uptime. Search returned `status=ok`,
  `loaded=true` and retained its six-day uptime. Cloudflare returns 403 on unauthenticated public health URLs;
  that pre-existing access response was not mistaken for an application regression.

### Deliberately deferred server installation

Automatic approval review required explicit host-installation approval. Nic responded that avoiding risk was the
priority. No CloudWatch agent, host timer, Grafana container or collector container was installed on a live VM.
The alternative is a separate local live dashboard and collector, with the database reached through SSM forwarding.
Existing AWS CPU/network/status metrics are available; memory/disk/container-health telemetry remains unavailable.
These missing sources must not appear as healthy zero values.

The user subsequently approved the restricted encrypted credential handoff for the local dashboard. The read-only
database credential, isolated-cache writer and temporary monitoring-only AWS session are encrypted with RSA4096
OAEP-SHA256 before entering SSM output. The local private key is protected with Windows CurrentUser DPAPI and a
user-only folder ACL. No administrator credentials are mounted in Docker. The AWS session is obtained by the existing
data-instance role assuming `eg-monitoring-read`; its trust was not widened. Collector direct-session mode checks
the exact AWS account and role and rejects administrator credentials.

Local live collection requires this laptop, Docker, the SSM connection and valid credentials. CloudTrail and GuardDuty
remain active independently. A production archive was prepared and uploaded to the private ops bucket but was not
installed; it is preparation evidence, not deployment evidence.

### Final live verification and use

Open **http://127.0.0.1:3301/d/eg-operations** for the local live dashboard. The synthetic demo remains on port 3300.
Chrome was signed in with the separate monitoring login; its dedicated cookie avoids conflicts with the demo.
The protected login file is outside the repository, in the authorized credential-handoff folder; its value is not
included in this report. The four views are Operations, Costs, Hosts, and Security/source health. Hosts shows an
overview of all four verified servers. Application panels use dev only, while AWS costs cover the whole account.

All three AWS sources completed successfully: November 1–5 billing buckets; enabled GuardDuty with zero findings;
and the full previous 24 hours of regional CloudTrail management events, 5,485 events across 99 action/source groups.
The original 1,000-event cap proved insufficient in this account. It was raised to a bounded 10,000 events with a
180-second request budget and explicit cap/deadline errors; partial snapshots are never accepted. Only the failed
CloudTrail lease in the isolated cache was reset for a controlled retry. Paid cost collection was not repeated.

The Grafana CloudWatch source was corrected to use the mounted read-role credentials directly. Final checks found
288 finite CPU readings per server and 288 healthy EC2 status readings per server. Browser inspection caught a
Grafana dimension-variable interpolation problem that the initial API tests, which substituted the variable, missed.
The live host overview now uses the four verified instance IDs directly and checks every panel without substitution;
there is no misleading selector. Memory/disk lack an agent and are labelled unavailable. Live operations displayed seven completed jobs in the
selected 24 hours, zero active jobs and a 4.15-minute P95 duration at inspection time; these are time-dependent values.

| Final check | Result |
|---|---|
| Actual live Grafana HTTP/database/CloudWatch checks | 52 passed at 19:19:52 UTC, including rejection of unresolved host variables, finite values for all four servers, authentication and denied raw application access |
| Local synthetic Grafana regression | 51 passed again at 19:11:27 UTC |
| Collector unit tests | 25 passed, including pagination/deadline and exact restricted-session identity |
| Real PostgreSQL integration | Nine passed, including the PostGIS-name spoofing guard |
| Infrastructure and encrypted-handoff tests | 19 passed |
| Whole monitoring Python lint/format | Passed; 22 files formatted correctly |
| Actual encrypted AWS credential renewal | Passed; renewed expiry 20:09:07 UTC |
| Local start shortcut | Passed end-to-end; only local monitoring containers recreated |
| Final cloud service check, 19:09:48 UTC | App/search HTTP 200; original container IDs unchanged; Postgres still running since 27 October |

Automatic credential renewal runs as a local background process while Grafana is running, renewing 15 minutes
before expiry. A file lock prevents duplicate renewal helpers. If the parent AWS login expires, it stops and marks
the dashboard `ACCESS RENEWAL REQUIRED`; sign in again with `aws login --profile earthgrep`, then use the renewal
shortcut. A deliberate local stop is respected. The watcher is not a permanent Windows service and does not start
at Windows boot; use the start shortcut after reboot. Closing this chat or the browser does not itself stop Docker.

Machine-specific shortcuts are in the existing `work/monitoring-tools/` folder:
`Start Earthgrep Monitoring.cmd` and `Renew Earthgrep Access.cmd`. The source launcher is
`infra/aws/monitoring/scripts/start-live.ps1`; it opens the SSM connection if absent, starts the isolated local
Compose project, and starts the renewal helper. Docker must be available. For shutdown, run `live.py down` as described
in the UI runbook; it affects only the local live monitoring project, not the demo or AWS services.

Final Chrome inspection visibly confirmed all four status cards and the CPU curves; a fresh local renewal helper
was started after the host-dashboard correction so later renewals preserve it. Credential-free screenshots are in
`work/monitoring-2026-11-05/monitoring-live-hosts.png` and `monitoring-live-security.png` outside the repository.

The earlier server-deployment archive is an unused preparation artifact from before the final collector fix.
Regenerate a reviewed archive from current source before any future host deployment; do not deploy the old upload.

### Reproducible receipts

All non-secret receipts remain in the existing `work/monitoring-2026-11-05/preview/` and
`work/monitoring-tools/` directories. Important commands: database repair
`bb9e13b0-219b-41d7-b886-9efdbff7beeb`; additional permissions verification
`62c0e891-185c-4f05-b8ad-2785afaef5f7`. The state version after the infrastructure deployment is
`ONNpHBDmv8ocWYGJUrlKuFo464dOnnmU`. No emails, PRs, Git pushes or public routes were created.

## Earlier local validation and read-only inventory

The following section records the earlier phase, before the deployment authorized above. Its baseline was main
`58ee61e9d0cb3229b4f58337c40bc00c0da0f984`. At that earlier point nothing had been committed, pushed or deployed.

## Delivered

Four authenticated Grafana dashboards cover operations, costs, security/source health and hosts. Restricted
PostgreSQL views support app/dev, v1/v2 deduplication, authoritative LLM billing and explicit unknown costs.
An independent collector caches aggregate AWS data in a separate monitoring database. Infrastructure is optional
and disabled by default. Three Grafana alert rules are provisioned with all notifications muted for review.

The original brainstorm was adapted to the current v2 schema. Initial production access is loopback Grafana
through SSM, without changing the app/dev Cloudflare tunnels. No public hostname, query-risk classifier,
Cloudflare analytics or Security Hub integration is included. See the [implementation guide](../../infra/aws/monitoring/README.md)
for decisions, rollout gates, data limits and recovery.

## Validation performed

| Check | Result |
|---|---|
| Grafana HTTP/SQL integration | 51 passed, including every PostgreSQL panel, both app/dev sources, authentication, denied raw reads/writes, billing totals and freshness boundaries |
| Collector unit tests with stubbed AWS | 15 passed |
| Real PostgreSQL integration | 9 passed, including role restrictions, v1/v2 accounting, concurrent collection claims and last-good data preservation |
| Infrastructure mocks and host-health fixtures | 15 passed; disabled configuration creates nothing, IAM/API contract matches, empty/stopped Docker is not reported healthy |
| Docker collector build and execution | Passed; imported offline with read-only filesystem, no capabilities and UID 65532 |
| Formatting, lint, workflow and Compose validation | Ruff, actionlint, `git diff --check` and production Compose syntax passed |
| Browser inspection | Local authenticated preview renders real fixture queries; synthetic data is explicitly labelled |

Three real full-stack Pulumi previews also succeeded against the current S3-backed stack using verified portable
CLI 3.272.0, `--refresh=false` and separate scratch configuration files:

| Preview | Creates | Unchanged | Updates | Deletes/replacements |
|---|---:|---:|---:|---:|
| Monitoring disabled | 0 | 133 | 1 | 0 |
| Core monitoring enabled | 23 | 133 | 1 | 0 |
| With optional CloudTrail and GuardDuty | 38 | 133 | 1 | 0 |

The one update in every preview is the existing `research-agents-md` S3 object, whose live content differs
from repository HEAD even after normalizing Windows line endings. It is unrelated to monitoring and must be
reviewed with Linus before any whole-stack deployment. This task did not edit that asset. The tracked production
configuration hash stayed unchanged; no `up`, state refresh, import or configuration write was run. Remote main
still matched the local baseline. Preview success does not prove deployment, live collection or alert delivery.
Receipts and scratch configuration are retained outside the repository in the existing
`work/monitoring-2026-11-05/preview/` directory alongside the repository checkout.

Runtime versions: Grafana 13.3.0, PostgreSQL 16.13, Docker Engine 29.7.2. Local credentials are random,
stored under ignored `.local/`, and excluded from the collector build context. No production credentials are
mounted in the fixture stack. Repeated startup preserves data and reloads provisioning; shutdown preserves volumes.

Final review corrected hourly CloudTrail freshness to 70 minutes (GuardDuty 20 minutes, cost 26 hours),
verified healthy-at-35/stale-at-80-minute CloudTrail cases, separated Docker collection success from service
health, and added meaningful failure/unknown-cost colors. Cached AWS MTD includes today's supplied estimate.

## Live access and inventory

AWS authentication initially failed because the CLI session had expired and the reachable Chrome profile lacked
the Harvard Google session. The Harvard portal sign-in and existing `eg-admin-nic` role selection succeeded;
`aws login --profile earthgrep` refreshed the CLI, and STS confirmed account `094028239533` and the expected role.
No new identity or permission was created.

Read-only inventory in `us-west-2` found these four running core instances:

| Name | Instance ID | Type |
|---|---|---|
| eg-data | i-020e2d328aaa680f5 | r7i.xlarge |
| eg-search | i-0906007e28ce2f9ce | i7ie.3xlarge |
| eg-app-1 | i-0aba044b7142d5364 | m7i.large |
| eg-app-2 | i-0d9ca390b34a4708e | m7i.large |

Lab and history-build instances were also running; account-wide costs include these. No CloudTrail trails
(including shadow trails), regional GuardDuty detector, `Earthgrep/Host` metrics, `/earthgrep` log groups or
`eg-monitoring-read` role were returned. This does not mean CloudTrail's default management-event history is absent.
The existing `eg-data` role matches the proposed trust, and core roles already have CloudWatch agent and SSM permissions.

The checked-in Pulumi configuration uses `earthgrep-mgmt`; this machine authenticates as `earthgrep`. Resolve
that explicitly in an isolated preview configuration rather than altering the team's checked-in profile or relying
on `AWS_PROFILE` to override an explicit provider setting. Production database query plans/load, host headroom,
live monitoring metrics and notification delivery remain unverified. Passing local tests does not replace those
rollout checks. No paid Cost Explorer collections, remote host commands or external notifications were run.

## Reproduce

From the repository root, with Docker and Python available:

```sh
python infra/aws/monitoring/scripts/local.py up
python infra/aws/monitoring/scripts/local.py test
uv run --project infra/aws/monitoring/collector --frozen pytest -c infra/aws/monitoring/collector/pyproject.toml infra/aws/monitoring/collector/tests
uv run --project infra/aws/monitoring/collector --frozen python infra/aws/monitoring/collector/tests/pg_integration.py
uv run --project infra/aws --frozen python -m unittest discover -s infra/aws/monitoring_infra_tests -v
```

The first collector command intentionally skips the nine database cases; the following command runs them against
fresh scratch databases. The HTTP receipt is `.local/test-report.json`. These are synthetic fixtures, not live metrics.
Open `http://127.0.0.1:3300/d/eg-operations`; username `nic`, password in `.local/grafana_password` beneath the
monitoring directory. Do not copy the password into handoffs. Stop only this test stack with `local.py down`.

The collector uses the same pinned uv 0.12.24 / Python 3.14 container image as the existing Earthgrep services.

Git and browser access were restored using Nic's existing `nicbohm` account. The old repository URL redirects
to `https://github.com/lHabetha/AC215_WorksOnMyMachine`; reloading the stale 404 page displayed the private repository.
Docker was repaired without a factory reset or
deleting images/volumes; prior runtime socket directories were preserved in dated recovery directories. Neither
repair changes cloud permissions. The workflow file is prepared but has not run
on GitHub because the branch has not been pushed.
