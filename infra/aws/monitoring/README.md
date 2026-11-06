# Earthgrep monitoring

An isolated, team-only operations dashboard for the current AWS deployment. Grafana supplies the UI; provisioned
dashboards, constrained database views, an AWS collector and optional Pulumi resources live in this repository.
The code is on the review branch `nic/monitoring-dashboard`, not merged into main. On 5 November, Nic authorized implementation:
the separate AWS monitoring stack and restricted dev-database views were deployed and verified. No application
containers, VM bootstrap, public routes or main infrastructure stack were changed. Host agent/Grafana installation
was deferred after Nic prioritized avoiding additional load on the live servers. The local live dashboard instead
uses SSM forwarding and restricted, encrypted credential handoff; it requires the laptop and its connection to run.
See the [5 November validation and handoff](../../../docs/reports/2026-11-05-monitoring-validation.md)
for the completed tests, restored access and read-only AWS inventory.

## What it answers

- App versus dev: jobs, completions, failures, in-progress v2 jobs and elapsed time.
- Model spend: the v2 billing ledger plus non-overlapping legacy job costs, broken down by opaque user identifier,
  model and purpose. A job is not necessarily a new geographic search.
- Fleet (home dashboard): every project VM with CPU, RAM and per-drive disk, plus bucket sizes (collector `fleet`).
- Host health: EC2 CPU and status checks; memory/disk from the CloudWatch agent on every VM.
- AWS spend and security: cached Cost Explorer totals, GuardDuty severity counts and recent CloudTrail action counts.
- Data health: collection errors, disabled sources and the timestamp of the last successful collection.

The original brainstorm predates the v2 schema. Summing `query_runs`, `messages.cost_usd` and `llm_calls` would double
count some jobs and charges. The views explicitly separate these records. Legacy v1 jobs are recorded at completion;
the dashboard cannot infer their active queue from that table. Job views retain a 31-day window and cost views a
93-day window. Longer selected ranges do not recover older rows.

## Start and test locally

See [UI-README.md](UI-README.md) for the portable launcher, local credentials file and smoke-test commands.
The local stack uses a separate PostgreSQL container with the real application schema and clearly labelled synthetic
fixtures. It neither connects to production databases nor mounts your AWS credentials. Grafana is bound to localhost
and requires login. Local fixture values are not claims about Earthgrep traffic, costs or security findings.

Data and collector tests: [data-README.md](data-README.md). Infrastructure mocks/config tests and opt-in settings:
[infra-README.md](infra-README.md). These suites are complementary: a passing mock is not a successful AWS deployment.

Local LIVE mode is currently provisioned for Nic's workstation. Its protected credential-handoff directory includes
the local DPAPI decryption helper and SSM tunnel launcher, which are not part of this repository. A fresh checkout
can run the synthetic fixture stack directly; another live workstation requires its own authorized credential
bootstrap and private connection. Do not copy Nic's credentials or private key to another machine.

## Security and load boundaries

- No changes to the API, agent query loop, app deployment, existing instance bootstrap or public application routes.
- No anonymous dashboard access, public Grafana port, embedded AWS keys, prompts, email addresses or full traces.
- Dedicated database reader restricted to monitoring views. Database permissions enforce this even if someone sends
  arbitrary SQL through Grafana. The collector has a separate writer in a separate monitoring database.
- Bounded connection pools, statement timeouts, time-windowed views and resource-limited containers. Review query
  plans and host headroom before installing on the data box; local tests cannot prove production has spare capacity.
- AWS access uses an assumed monitoring read role from the instance role, never Nic's administrator credentials.
- No scheduled email deliveries in the local stack. SNS subscriptions require separately approved recipient config.
- Logs and exported dashboard definitions must not contain passwords or tokens. Use the protected environment files
  documented in the component runbooks; do not copy them into a PR or a chat.

## Deployment ownership and remaining rollout

1. Refresh AWS authentication, verify account `094028239533` and region `us-west-2`, and inspect current instances,
   existing CloudTrail trails, GuardDuty detectors, database migrations and available data-box resources.
2. Review the feature branch. Split the eventual review into infrastructure, database/collector and dashboard changes
   if useful. Preserve the team's existing feature-branch/PR workflow.
3. Run the local tests, then a **full preview of the separate `earthgrep-monitoring/prod` project**, from
   `infra/aws/monitoring/stack/`, using an up-to-date checkout. Its state is separate from `earthgrep/prod`; the main
   infrastructure entrypoint does not import monitoring. Investigate every replacement/deletion. Preserve this
   ownership separation when the code is eventually reviewed and merged.
4. Apply approved monitoring resources through that separate project. Existing trails/detectors need
   explicit adoption or reference; do not create duplicate audit billing or replace someone's existing detector.
5. Run the explicitly documented database setup with an administrator, one database at a time. Index changes are
   separate concurrent operations, not application-startup migrations. Check permissions and query plans afterward.
6. Host CloudWatch agent: installed on every VM tagged Project=earthgrep by the SSM association
   `eg-cloudwatch-agent` (`fleet-agent.sh`, config `cloudwatch-agent.json` in SSM parameter
   `AmazonCloudWatch-earthgrep`), applied by `scripts/deploy-ops.sh`. The Fleet dashboard shows it (`ops.md`).
7. A persistent, resource-limited monitoring Compose stack on the data box remains a future approved deployment.
   For the present local live mode, use the dedicated launcher and restricted credentials; synthetic fixture mode
   remains separate. The data box currently has application tables in `earthgrep_dev` only, so live provisioning
   enables dev only. Do not create application migrations or placeholder app data to satisfy monitoring.
   For a future host deployment, use protected environment files.
   Initial access is **SSM port forwarding plus Grafana login**: it requires no inbound firewall opening or change to
   app/dev tunnels. Validate failed login, data-source health, refresh rate, host load, AWS-role identity and stale data.
8. Only then enable approved notification recipients and test delivery. Email recipients must confirm SNS subscriptions.

**Team access (Linus, 5 Nov 2026): https://ops.earthgrep.com**, see [ops.md](ops.md). Cloudflare Access with an
email allowlist (teammates, mentor; one-time code or Google, no Cloudflare account) in front, Grafana verifying the
Access JWT behind it, Grafana on the data box at `10.40.1.11:3300` reached through a route on the existing
`earthgrep-app` tunnel (the App VMs' connectors, like `luka.earthgrep.com`; no new connector) and a security group
rule that admits only the App VMs. Grafana's password login stays as defense in depth and break-glass access.

## Cost controls and intentionally separate work

The supplied plan's $40–70/month figure is a budget envelope, not a verified price quote. Custom metrics, log ingestion,
metric API requests, KMS keys and GuardDuty have usage-based costs. Configure a small host set, ordinary-resolution
metrics, bounded retention and cached billing reads; inspect actual usage before expanding. Cost Explorer must never
run on each browser refresh. No new EC2 instance is required by this design.

Cloudflare request/country/bot analytics, Security Hub, raw query inspection and automated “dangerous search” labelling
are not enabled. These require separate source permissions or product/privacy decisions. In particular, a military or
infrastructure research topic is not evidence of abuse. This version does not add an LLM call, block a query or alter
user behavior to implement that optional brainstorm idea.

## Recovery

Stop only the dedicated monitoring Compose project to remove its runtime load. Do not stop the application's
Postgres, Redis, app or search containers. Keep monitoring volumes and logs for diagnosis. Removing monitoring views
or disabling paid AWS resources is a separately reviewed rollback, not part of local `down`.

## Reference material

- [Grafana PostgreSQL permissions](https://grafana.com/docs/grafana/latest/datasources/postgres/configure/)
- [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/)
- [CloudWatch agent configuration](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-Configuration-File-Details.html)
- [Cost Explorer pricing](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/)
- [CloudTrail event history](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/view-cloudtrail-events.html)

CloudTrail already provides a regional management-event history; a persistent trail is an additional resource, not
the first existence of audit history. All production claims must be checked against the actual account at rollout.
