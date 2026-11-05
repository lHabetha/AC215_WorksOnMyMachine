# Monitoring data: contracts, permissions and validation

This is an optional component, not an API/agent dependency. Nothing here changes a
query's execution path, stores prompts in the dashboard, or runs an LLM to judge a
user. The databases and application migrations must already exist before installation.

## PostgreSQL installation (explicit administrator operation)

Review the current source and target first. Do not run fixture scripts on the live
databases. The application must already include migrations 0001 through 0006.

1. Supply a strong generated `MONITOR_DB_PASSWORD` via a protected environment/file
   loader. Never place a password in SQL source, command arguments or a shell transcript.
2. As database owner, run `sql/01_indexes.sql` with `psql -X -f` separately against
   `earthgrep_app` and `earthgrep_dev`. Concurrent index builds avoid blocking normal
   writes but still consume I/O; schedule and observe this step. It cannot run inside
   a transaction. Inspect invalid indexes if a concurrent build is interrupted.
3. Run `sql/02_app_views.sql` on each application database with `psql -X -f`.
4. Create a separate `earthgrep_monitoring` database as owner. Set a different
   generated `MONITOR_COLLECTOR_PASSWORD`, and run `sql/03_aws_store.sql` there.
5. Grafana connects as `earthgrep_monitor`; the collector connects only to the
   monitoring database as `earthgrep_monitor_writer`. Neither receives application
   administrator credentials. The reader's six-connection limit is cluster-wide;
   cap each of the three Grafana PostgreSQL data sources at two connections.

The scripts are repeatable and fail on SQL errors. Existing monitoring roles with
powerful attributes or memberships are rejected, not silently trusted. The app
installer also rejects raw-table access or schema CREATE privileges. Reader queries
have a two-second statement timeout, 500 ms lock timeout, and default read-only
transactions. Database object grants enforce read-only access even if the client
changes its transaction default. PostgreSQL's standard temporary-table permission
may still exist through PUBLIC; no permanent CREATE or raw application grants are
given. No privileges of other application roles are revoked.

Existing PostGIS installations grant PUBLIC SELECT on `spatial_ref_sys`,
`geography_columns` and `geometry_columns`. The guard permits only SELECT on those
three reference/metadata objects when PostgreSQL confirms actual membership in the
PostGIS extension. A same-named ordinary table is rejected, as is any write privilege.
This preserves existing extension grants without granting access to application rows.

## Application views

Both `earthgrep_app` and `earthgrep_dev` expose the same contracts; separate data
sources identify the environment without trusting a user-supplied label.

| View | Columns / interpretation |
|---|---|
| `monitoring.jobs` | `job_id`, `created_at`, `finished_at`, `status`, `harness`, `user_key`, `duration_ms`, `cost_usd`, `cost_known` |
| `monitoring.cost_events` | `created_at`, `user_key`, `harness`, `purpose`, `model`, `cost_usd` |

`jobs` covers the last 31 days. It counts agent jobs, including conversational
replies, not unique searches or HTTP requests. V2 agent messages win over a v1
`query_runs` fallback with the same job ID. Duplicate message IDs for one job are
resolved by newest creation timestamp/ID. V1 only writes a row after completion,
so v1 active queue size is not observable from this view. A running v2 job has
NULL duration until it finishes; duration includes the time since message creation
and is not pure model latency. Purged chats remove their job rows.

Costs are derived independently: the v2 `llm_calls` ledger survives purged chats,
records unique provider responses, and includes delayed reconciliation. Its
values are authoritative over the cached `messages.cost_usd`. Legacy job costs
are included only when no v2 message/ledger overlaps. Thus total spend can exceed
the sum of visible job costs, and cost per visible job is not total spend divided
by job count. `cost_events` covers 93 days; it includes title/feedback costs as well
as agent/check costs. Unknown costs remain NULL; absence of ledger entries is not
asserted to mean free. Display unknown cost counts explicitly.

`user_key` is a deterministic hash of the opaque application ID, useful only for
comparing usage inside the team dashboard. It is pseudonymous, not a claim of
irreversible anonymization. The views exclude email/name/password hashes, prompts,
chat titles, free-text errors, raw events, traces and geographic coordinates. Concept
and region breakdowns are deferred until a stable sanitized taxonomy is defined;
free-text concept cards/scopes are deliberately not exposed as substitutes.

## AWS collector

The collector assumes only `arn:aws:iam::094028239533:role/eg-monitoring-read` and
requires `AWS_REGION=us-west-2`. Its source credentials should be the data VM's
instance role. Role/account/region mismatch fails before AWS collection. No AWS
keys are stored in provisioning files. Credentials for the read role are refreshed
for each due source, so a long-running container does not keep an expired STS session.

Environment:

- `MONITORING_DSN_FILE` (preferred), or `MONITORING_DSN`: separate database writer DSN.
- `MONITOR_AWS_ROLE_ARN`: the exact read-role ARN above.
- `AWS_REGION`: `us-west-2` (default).
- `MONITOR_GUARDDUTY_DETECTOR_ID`: existing detector ID; unset means visibly disabled.
- `MONITOR_SOURCES`: comma-separated `cost,guardduty,cloudtrail` (default).
- `MONITOR_AWS_DIRECT_ROLE=true`: optional local operator mode using an explicitly
  authorized, short-lived monitoring-role session in a protected mounted AWS shared
  credentials file. Each collection creates a fresh SDK session, rereads renewed
  credentials and verifies STS identity against the exact account and read-role ARN.
  Administrator, user and wrong-role credentials are rejected. This mode skips
  AssumeRole; the normal host instance-role path remains the default. Never mount
  the operator's administrator credential directory into the collector.

Run `python collector.py`, or `python collector.py --once` for one due-source pass.
The one-shot mode still honors persisted polling intervals; it does not force paid
requests. It exits nonzero on a due-source failure. A skipped/not-yet-due source
is not a fresh validation; inspect `collection_status` and its timestamps.

| Source | Interval | Meaning / limit |
|---|---|---|
| Cost Explorer | 24 hours | Daily month-to-date `UnblendedCost` in USD, billing account-wide; includes estimated days. CE is called in us-east-1. Not a resource-only Earthgrep allocation or final invoice. |
| GuardDuty | 15 minutes | Aggregate unarchived findings by severity in us-west-2; no descriptions, IPs or identities retained. GetDetector verifies active monitoring. Missing/disabled detector is visibly disabled, not zero threats. |
| CloudTrail | 1 hour | Management event counts by AWS event source/name for the preceding 24 hours in us-west-2. At most 10,000 events / 200 pages and a 180-second request budget per poll. Truncation/time exhaustion is an error and preserves previous data, not a complete audit. |

The database atomically claims each due source before AWS calls. Concurrent
replicas or restarts cannot multiply requests during the interval. Retries have
bounded AWS timeouts and attempts; CloudTrail pagination is rate-limited. Failed
collections preserve last-success data/time and write sanitized error codes.
Dashboards must show source status and age beside cached numbers. No data or stale
data must not be rendered as a green zero.

`monitoring.collection_status` stores source/status/attempted_at/succeeded_at/error_code.
`aws_cost` stores date/amount_usd/estimated/collected_at (93-day cleanup).
`security_counts` stores severity/finding_count/collected_at.
`audit_counts` stores event_source/event_name/event_count/period_start/collected_at.
Security and audit counts are replaced transactionally with each successful snapshot;
they are not a historical event warehouse. No alert emails are sent by the collector.

## Tests

The standalone collector project has a locked dependency set and can be tested
without AWS using `uv run --project infra/aws/monitoring/collector pytest` (from its
own directory or with the explicit test configuration/path). Botocore stubs validate
actual API parameter shapes. Unit tests cover decimal cost precision, missing/partial
billing data, severity bands, pagination/deduplication, truncation and error redaction.

Real PostgreSQL integration tests live in `collector/tests/test_postgres.py`. Opt in
only with fresh local fixtures: `MONITOR_TEST_DISPOSABLE=1`, `MONITOR_TEST_APP_DSN`
(reader), `MONITOR_TEST_AWS_DSN` (writer). Apply `04_app_fixture.sql` to the app fixture
DB and `03_aws_store.sql` to the monitoring fixture DB. Tests verify real SQL totals,
unknown costs, role denials, atomic concurrent claims, and preservation of last-good
data after failures. The AWS-store test mutates the disposable cost snapshot/status;
reapply local fixtures afterward if a deterministic visual demo is needed.

Fixtures are visibly synthetic. They include PRIVATE marker strings that must not
appear through monitoring views, overlapping v1/v2 jobs, cancelled/running jobs,
duplicate ledger inserts, deleted-chat spend and NULL costs. The app fixture has
six jobs and $0.25 recorded spend, not the deliberately wrong cached message/fallback
amounts. AWS fixtures deliberately include one source error to exercise degraded UI.

From the repository root, the reproducible commands are:

```sh
uv sync --project infra/aws/monitoring/collector --frozen
uv run --project infra/aws/monitoring/collector pytest -c infra/aws/monitoring/collector/pyproject.toml infra/aws/monitoring/collector/tests -q
python infra/aws/monitoring/scripts/local.py up
uv run --project infra/aws/monitoring/collector python infra/aws/monitoring/collector/tests/pg_integration.py
docker build -f infra/aws/monitoring/collector/Dockerfile -t earthgrep-monitoring-collector:local .
```

The integration runner accepts no external target DSN. It creates randomly named
scratch databases in the local Compose Postgres service and retains them for inspection,
leaving Grafana's demonstration databases unchanged. The normal unit-test invocation
skips the nine database tests unless explicitly configured; the integration runner
actually executes them. The Docker build uses a per-Dockerfile allowlist, so unrelated
repository files, `.local` secrets and virtual environments are not sent in its context.

AWS's [GetCostAndUsage](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetCostAndUsage.html)
and [DateInterval](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_DateInterval.html)
contracts define the inclusive start and exclusive end dates used here. Billing data
is delayed/estimated; a successful API call is not proof of a finalized invoice.

## Verified live handoff, 5 November 2026

- The actual application data is in `earthgrep_dev`. Its monitoring views and three
  concurrent indexes were installed and verified. `earthgrep_app` has no application
  tables; it was not migrated or populated and must not be shown as a healthy empty app.
- `earthgrep_monitoring` is a separate cache database. Actual TCP login checks confirmed
  reader SELECT works, raw application SELECT and SET ROLE postgres are denied, the
  reader cannot write the views, and the cache writer cannot access the app database.
  Reader default transactions are read-only with a two-second timeout. A live jobs
  count used the ledger index and completed in 4.293 ms at the observed data size.
- Grafana and the collector run locally through an authenticated SSM PostgreSQL tunnel.
  No new host packages or monitoring containers were installed on the application/data
  servers. The local collector accepts only the verified temporary `eg-monitoring-read`
  role in direct mode. Its credentials and the tunnel require renewal/availability.
- All three AWS sources returned `ok`. Cost Explorer returned November 1–5 buckets.
  GuardDuty returned zero findings and its detector was separately verified ENABLED.
  CloudTrail completed API pagination for the full regional 24-hour window ending
  `2026-11-05T19:05:08Z`: 5,485 events in 99 source/action groups. This is an observed
  snapshot, not a guarantee of complete security coverage or final event delivery.
- The original 1,000-event bound was too small for this account. The tested replacement
  allows at most 10,000 events and a 180-second request budget; each next request reserves
  30 seconds for its bounded retries. Overflow/time exhaustion remains an explicit error,
  preserves the previous snapshot and never displays partial counts as a complete audit.
- Validation: 25 collector unit tests, 9 actual PostgreSQL integration tests, and the
  additional same-named non-PostGIS-table rejection check passed. Credentials were not
  printed or committed. Publishing the review branch was authorized after this live verification.
