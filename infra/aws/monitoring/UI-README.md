# Earthgrep monitoring interface

This is an optional Grafana OSS stack. It is separate from the app and dev stacks and is not deployed by
starting those stacks. All dashboards and data sources are provisioned from reviewed files. Generated JSON
contains queries and presentation configuration, never source rows or credentials.

**Current deployment, 5 November 2026:** Grafana and the collector run locally on Nic's computer, with real
dev/AWS data. No monitoring containers or CloudWatch host agents were installed on the cloud servers.
The private SSM connection forwards local PostgreSQL port **15433** to the data server's loopback **5432**.
The local LIVE dashboard is **http://localhost:3301**; the isolated synthetic preview remains on port **3300**.

## Local LIVE dashboard

`compose.live.yml` is a separate project with its own Grafana volume, login cookie and resource limits.
Only the initialized dev database is provisioned. Database access uses restricted monitoring views; the
collector can write only the dedicated monitoring database. AWS access uses an exact, temporary monitoring
read role, with no admin credentials mounted into either container. Credentials remain in a Windows
user-restricted folder outside the repository and arrive through an RSA-encrypted handoff.

After the initial approved handoff and private connection are ready:

On Nic's configured workstation, **Start Earthgrep Monitoring.cmd** and **Renew Earthgrep Access.cmd** in the
sibling `work/monitoring-tools` folder provide the normal entry points. The start shortcut opens/reuses the
private connection, starts the dashboard and keeps the renewal helper running. The repository equivalent is
`pwsh -File infra/aws/monitoring/scripts/start-live.ps1`; it reads the previously saved local launcher paths.
The lower-level commands are:

```sh
python infra/aws/monitoring/scripts/live.py start --secrets-dir <protected-handoff-folder>
python infra/aws/monitoring/scripts/live.py test --secrets-dir <protected-handoff-folder>
python infra/aws/monitoring/scripts/live.py watch --secrets-dir <protected-handoff-folder>
```

`start` reuses valid credentials or renews them when less than 15 minutes remain. `watch` is a single local
process that renews access 15 minutes before expiry, refreshing only the local monitoring containers so
Grafana also reloads its AWS credentials. It exits when Grafana is deliberately stopped. If the user's
Earthgrep AWS login has expired, it writes an actionable status and marks the dashboards **ACCESS RENEWAL
REQUIRED**; it never falls back to administrator credentials. The current expiry is visible in every dashboard.
The separate private tunnel and Docker must remain running; sleeping or closing the computer interrupts access.

For manual renewal, run `scripts/renew-live.ps1`; it reads only the saved launcher paths and does not require
copying passwords. The username is `nic`; the initial browser login can reuse its existing session. Credentials
are never embedded in a URL. `live.py down --secrets-dir <protected-handoff-folder>` stops the local services
without deleting their data. The renewal helper detects that stop and exits.

Host CPU and EC2 status metrics are live. Memory and root-disk charts explicitly remain unavailable because
installing a host agent was not selected. Source-health rows distinguish successful, missing, failed and stale
collection; email notifications remain unconfigured. Live verification checks actual finite CPU/status samples,
not just successful empty HTTP responses, as well as every SQL panel and authentication restrictions.
The local Hosts page shows all four core servers together, with four status cards and four CPU charts refreshed
every five minutes. Its metric queries contain the inspected instance IDs directly; regression checks reject
unresolved dimension variables and exercise the exact queries sent by the browser.

## Local preview and verification

Requires Docker Compose and Python 3.12 or newer. From the repository root:

```bash
python infra/aws/monitoring/scripts/local.py up
python infra/aws/monitoring/scripts/local.py test
```

Open `http://127.0.0.1:3300/d/eg-operations`. Username: `nic`. Read the generated password locally from
`infra/aws/monitoring/.local/grafana_password`. Do not paste it in a chat or commit it. The `.local` directory
ignores its own contents. The runner does not print credentials and redacts known secret values from errors.

The preview is visibly marked **SYNTHETIC**. It uses an isolated Postgres container with the real repository
migrations, restricted monitoring views and deliberately imperfect fixtures. It never mounts AWS credentials,
runs the cloud collector, connects to production, or sends emails. The host dashboard intentionally has no live
metrics. A failed CloudWatch request is not replaced by invented values.

Stop without deleting local volumes:

```bash
python infra/aws/monitoring/scripts/local.py down
```

`up` can be repeated: migration filenames are recorded in each fixture database, existing fixture rows are kept,
and monitoring views/provisioning are refreshed. The script never runs `docker compose down --volumes`.
Fixtures become stale with time by design; they are not a continuous synthetic traffic generator.

## Dashboards

| Dashboard | Interpretation |
|---|---|
| Operations | App/dev selector; job count, active v2 jobs, completed-job failure rate, P95 duration, status and recent identifiers |
| Costs | Authoritative LLM ledger plus non-overlapping legacy costs; unknown-cost jobs, per-user keys, model/purpose, cached AWS cost freshness |
| Security and source health | Missing/disabled/stale/error/ok collection, fresh GuardDuty counts, fresh regional CloudTrail management counts |
| Hosts | Selected EC2 instance CPU, memory, root disk and status checks, using CloudWatch; agent metrics require installation |

All times are UTC. Jobs cover the most recent 31 days and cost events 93 days. The time picker cannot recover
older records through these views. V1 records exist only after job completion, so active v2 counts do not
describe the entire legacy queue. Job counts are not necessarily geographic search counts. User keys are
pseudonymous identifiers, not proof of anonymization.

Cost totals use `llm_calls`, not the cached `messages.cost_usd`, and can include spend belonging to purged chats.
Unknown cost is not interpreted as a free job. AWS month-to-date cost includes today's bucket if AWS supplies
it and may be estimated. It is cached daily, not a live bill, and is hidden when collection fails or is older
than 26 hours. GuardDuty findings are hidden after 20 minutes; hourly CloudTrail collection stays fresh for
70 minutes. Failed security sources are hidden immediately. These same limits apply to the source-health
table and freshness alert, so a normal hourly CloudTrail interval does not cause a false stale warning.

## Alerts and notification safety

Three provisioned rules evaluate once per minute, with five minutes of persistence:

- App failed-job ratio above 20% over 15 minutes, only after at least five finished jobs.
- App recorded LLM spend above USD 10 over one hour.
- Missing, stale or failed AWS collection; explicitly disabled sources do not page.

These are **proposed initial thresholds**, not team-approved operational limits. Missing query results produce
`NoData`; evaluation failures produce `Error`, never `OK`. All Earthgrep rule notifications are muted by a
provisioned all-week review interval. Its fallback contact point is loopback only, not an external service.
There are no configured email recipients. Alerts can be inspected locally but do not notify anyone. Before
production notifications, review thresholds, replace the review receiver with an approved destination, and
remove the mute interval deliberately. AWS/SNS alarms are separately defined in `monitoring.py`.

## Future server deployment: not installed

`compose.production.yml` is a reviewable definition, not a deployment instruction to run immediately. It runs
on the data VM with bounded memory/CPU and loopback-only Grafana at port 3300; it adds no inbound network rule.
The initial access route is authenticated AWS SSM port forwarding plus Grafana login. The administrator can
create individual team accounts with Viewer access; self-signup and anonymous access are disabled. Viewer
access does not make arbitrary SQL safe: the PostgreSQL role itself must remain restricted to monitoring views.

Before any deployment, independently review existing resources, VM memory headroom, database query plans,
the optional Pulumi module, and the deployment preview. Install database views as described in `data-README.md`.
Never use Nic's admin credentials for a server process. Both Grafana and the collector assume the restricted
monitoring role using the VM's instance role.

Supply a protected `MONITOR_SECRETS_DIR` containing:

- `grafana_password`, readable by Grafana UID 472, with restrictive host permissions.
- `monitor_db_password`, readable by Grafana UID 472 and matching the dedicated monitoring reader.
- `collector_dsn`, readable by collector UID 65532; a DSN for `earthgrep_monitor_writer` in the separate
  `earthgrep_monitoring` database at `127.0.0.1:5432`.

Also set `MONITOR_GRAFANA_ADMIN_USER` and `MONITOR_AWS_ROLE_ARN`; optionally
`MONITOR_GUARDDUTY_DETECTOR_ID`. Missing required settings fail closed. The production services use host
networking solely to reach loopback Postgres/SSM and instance metadata. Plain PostgreSQL transport is confined
to loopback; do not change the host to a remote address without configuring validated TLS.

No Cloudflare routes, DNS records, email recipients, app APIs or query execution paths are modified. A future
`monitoring.earthgrep.com` route requires an explicitly reviewed dedicated tunnel and team-only Access policy;
keep the Grafana login until verified identity integration is implemented. Never trust an unvalidated email header.

## Future server packaging and private access

The following describes the prepared alternative, **not the current local LIVE installation**. Inspect which
application databases have their application's schema before packaging. Do not run application
migrations just to make a monitoring panel work. The live inspection on 5 November found `earthgrep_dev`
initialized and `earthgrep_app` empty, so the initial production bundle enables **dev only**:

```sh
python infra/aws/monitoring/scripts/bundle.py --available-environments dev --instance-id i-020e2d328aaa680f5
```

The bundle builder reads an explicit file allowlist, renders only available data sources and corresponding
alerts, sets the default host, labels the live data scope, and verifies every archived file's checksum.
Fixtures, local passwords, caches and unrelated repository files are excluded. Generated bundles and receipts
remain ignored under `.local/releases`. The live application remains unchanged. When the application owner
initializes the app database, install its monitoring views and regenerate with `--available-environments app dev`.

Transfer the encrypted bundle through the existing private operations bucket under `logs/data/monitoring-deploy/`,
verify its SHA256 on the host, and extract to a new release directory. After the database and IAM gates pass,
`scripts/production_setup.py` creates Grafana's password on the host and preserves it on repeat runs. No secrets
belong in the bundle or shell output. Run Compose only with the protected secrets directory and reviewed role.

The private tunnel maps local port **3301** to host loopback port **3300**, leaving the synthetic preview on
local 3300 untouched. With the official AWS Session Manager plugin installed, use:

```sh
aws ssm start-session --profile earthgrep --region us-west-2 --target i-020e2d328aaa680f5 --document-name AWS-StartPortForwardingSession --parameters '{"portNumber":["3300"],"localPortNumber":["3301"]}'
```

Then open `http://localhost:3301` and use the separate Grafana login. The tunnel requires an active AWS session;
closing it removes the local connection without stopping monitoring on the server. No public URL is created.

`scripts/live_verify.py` verifies production authentication, available sources, alerts and every SQL panel without
printing data rows. Add `--instance-id` to query the four host panels through the assumed CloudWatch role.
Use `--available-environments dev` for the initial deployment and read the password only from its protected
host file. Source collection may still be missing, disabled or failed; inspect the source-health dashboard,
which reports those conditions instead of substituting healthy zeroes.

## Tests and maintenance

`scripts/local.py test` checks authentication, four provisioned dashboards, three alert rules, every PostgreSQL
panel through Grafana's real HTTP query API, both app/dev data sources, fixture spend/deduplication, denied raw
table access/writes, private-text absence, stale-data suppression and failed-source suppression. CloudTrail
boundary checks verify that a 35-minute-old collection stays visible/healthy and an 80-minute-old collection
is hidden/stale, including the alert query. It writes a
credential-free receipt to `.local/test-report.json`. Collector and infrastructure tests are documented separately.

Edit `grafana/build.py`, then run it or repeat `local.py up` to regenerate checked-in production dashboard JSON.
Provisioned dashboards are not editable through the UI. Grafana plugin signature verification remains enabled;
no unsigned plugins or custom marketplace plugins are required.

Sources: [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/),
[PostgreSQL data source security](https://grafana.com/docs/grafana/latest/datasources/postgres/configure/),
[Grafana no-data/error handling](https://grafana.com/docs/grafana/latest/alerting/fundamentals/alert-rule-evaluation/nodata-and-error-states/).
