# Optional AWS monitoring resources

The independent `earthgrep-monitoring/prod` Pulumi project owns these resources;
the main `earthgrep/prod` application stack does not import or own them. This keeps
application deployments independent while the monitoring branch awaits review.
`monitoringEnabled` defaults to false; the reviewed standalone prod configuration
explicitly enables it. A disabled module creates no resources or discovery calls. Existing
instance definitions, security groups, database boot scripts and Cloudflare tunnels
are unchanged. Grafana's initial access path is its own login through a localhost
SSM port-forward, not a public port or hostname.

## Deployment verified 2026-11-05

The reviewed deployment created 38 AWS resources plus the monitoring stack from
18:43:13 to 18:44:41 UTC. No existing resource was updated, replaced or deleted.
A subsequent full preview with live refresh reported 39 unchanged resources and
zero pending changes. The application stack's config and state were not changed.

- Read role: `arn:aws:iam::094028239533:role/eg-monitoring-read`; trust is exclusively
  `eg-data`, and IAM simulation permits the data role to assume it.
- GuardDuty detector: `06cb928913254345af4822bb79431477`, enabled; optional protection
  plans and automatic agent-management sub-options verified disabled.
- Trail: `eg-monitoring-audit`, logging enabled; first delivery confirmed at
  18:48:52 UTC with no reported delivery errors. No audit event bodies were read.
- Audit bucket: `earthgrep-audit-094028239533-us-west-2`, AES256 and all public-access
  blocks verified; management events only, no data-event selector.
- Health log group: `/earthgrep/monitoring/health`, retention 14 days.
- SNS: `arn:aws:sns:us-west-2:094028239533:eg-monitoring-alerts`, customer-KMS encrypted;
  zero subscriptions. No email recipient has been selected or contacted.
- Twelve CPU/status/memory alarms cover the four core instances in the standalone
  prod config. Memory alarms remain insufficient-data until host metrics arrive.

The separate state lives at
`s3://earthgrep-pulumi-094028239533-usw2/.pulumi/stacks/earthgrep-monitoring/prod.json`.
Keep `stack/Pulumi.prod.yaml` and this project when integrating the branch. Continue
using `create` for the detector this stack now owns; `existing` is for detectors
owned elsewhere and would remove this resource from the desired state. Do not
import monitoring into the main application project or copy its resources there.
Host installation and an actual data-host AssumeRole check are separate from the
control-plane verification above. No notification delivery was tested because no
subscriber is configured.

## Prerequisites and configuration

Inspect live AWS state and the current main branch before enabling anything. The
AWS code has its own locked environment (`uv sync --project infra/aws --frozen`).
The standalone entrypoint at `infra/aws/monitoring/stack` reuses that environment.
Use backend `s3://earthgrep-pulumi-094028239533-usw2`, project `earthgrep-monitoring`,
stack `prod`, and the existing KMS alias `awskms://alias/earthgrep-pulumi?region=us-west-2`.
Authenticate with your own authorized AWS profile; no developer profile is pinned
in the monitoring config. Do not copy the main project's state or config into this project.
Review a **full-stack Pulumi preview**; no changes should replace
existing instances, databases, volumes, buckets or network resources. Do not deploy
from an outdated checkout or use an untargeted `pulumi up` without that review.

| Pulumi key (`earthgrep-monitoring:` prefix) | Default | Meaning |
|---|---|---|
| `monitoringEnabled` | false | Register the additive monitoring resources |
| `monitoringInstances` | `{}` | Explicit mapping, e.g. `{"eg-data":"i-0123456789abcdef0"}`; replace example with current IDs; max eight |
| `monitoringLogRetentionDays` | 14 | 7, 14 or 30 days for sanitized health logs |
| `monitoringAlertEmails` | `[]` | Explicit approved recipients only; applying requests SNS email confirmation |
| `monitoringGuardDutyMode` | `off` | `off`, `existing`, or `create` |
| `monitoringGuardDutyDetectorId` | unset | Required with `existing`; references it without taking ownership or changing it |
| `monitoringNoExistingDetectorConfirmed` | false | Must be true for `create`, after checking current region |
| `monitoringCreateTrail` | false | Create an additional persistent management-event trail only if necessary |
| `monitoringNoExistingTrailConfirmed` | false | Required before creating that trail, after checking account/organization trails |

An empty instance mapping deliberately creates no EC2 alarms. Add active serving
instances only; intermittent research jobs otherwise generate noisy missing-data
alerts. The account and region are restricted to `094028239533` / `us-west-2`.

The module exports `monitoring_read_role_arn`, `monitoring_alert_topic_arn`,
`monitoring_log_group_name`, `monitoring_guardduty_detector_id`, and (if created)
`monitoring_trail_arn`. No secrets are exported.

## Credentials and boundaries

`eg-monitoring-read` trusts only `arn:aws:iam::094028239533:role/eg-data`. A new,
separate inline policy allows that existing data role to assume the monitoring
role; it does not replace the data role's existing policies. Use instance-role
credentials and STS role assumption, not Nic's admin profile or static access keys.
Keep STS credentials refreshed in long-running collectors.

Permissions cover CloudWatch metrics/alarms, minimal EC2 inventory, the one
sanitized health log group, Cost Explorer `GetCostAndUsage`, budget viewing,
GuardDuty finding statistics, and CloudTrail management-event lookup/trail status.
Metrics/discovery APIs requiring `Resource: "*"` are constrained to Oregon where
applicable. Billing APIs are global. GuardDuty reads are scoped to this account and
region (and the configured detector when known). No Secrets Manager, IAM mutation,
S3 object-body, or raw GuardDuty finding-body access is granted.

This role is read-only in AWS; PostgreSQL needs its own restricted monitoring role.
Grafana must use its assumed role ARN and metadata-based default AWS authentication.
Neither role assumption nor this module restricts other containers from the data
host's metadata service; host/SSM access remains privileged. Run monitoring only on
the trusted team-operated host with appropriate container isolation.

### Local live access without server installation

The November rollout uses local Grafana/collector containers and an authenticated
SSM PostgreSQL port-forward. No CloudWatch host agent, health timer, or monitoring
container was installed on the AWS hosts. Existing EC2 metrics remain available;
memory/disk and container-health logs remain unavailable until a later approved
host rollout. Missing sources must not be presented as healthy zeros.

`scripts/issue_readonly_credentials.py` renews narrowly scoped AWS credentials:

```powershell
python infra/aws/monitoring/scripts/issue_readonly_credentials.py `
  --public-key <protected-handoff-directory>/public.pem `
  --output <protected-handoff-directory>/aws-credentials.encrypted.json `
  --aws-cli <absolute-path-to-aws.exe> --profile earthgrep
```

This helper verifies the AWS account, then sends one bounded SSM command to the
existing `eg-data` instance. That command checks its instance-role identity and
assumes `eg-monitoring-read` for 3,600 seconds. It uses already-installed Python,
AWS CLI and OpenSSL, with pipes instead of temporary host files. It makes no
package, service, container or application changes. Credentials are encrypted in
384-byte RSA4096 OAEP-SHA256 chunks; SSM and the saved receipt contain ciphertext
only. Failed identity checks or encryption produce no partial plaintext output.

The local handoff tool decrypts using a current-user DPAPI-protected private key
and writes inside the restricted handoff directory, outside the repository. Only
the derived `scoped-aws/credentials` directory is mounted read-only into local
containers. No administrator profile, session, `.aws` directory, private RSA key
or Docker socket is mounted. On 2026-11-05 the exact mounted credential file was
independently checked with STS and returned
`arn:aws:sts::094028239533:assumed-role/eg-monitoring-read/earthgrep-local-monitoring`.

The collector's direct-role mode validates that exact account and role before
collecting and rereads the shared file on each collection. Renew before the
one-hour expiration; local Grafana may need restarting to invalidate its AWS SDK
credential cache. Renewal requires a valid local admin session for the SSM control
request, but that admin session is never supplied to a container. If authentication,
SSM, the data host, required existing tools, or the private tunnel is unavailable,
the helper fails and data eventually becomes stale. There is no administrator or
public-network fallback. This local mode depends on the laptop remaining on.

## Host metrics and logs

`cloudwatch-agent.json` is a reviewed configuration artifact, not an auto-install
hook. After a separate approved rollout, install the official CloudWatch agent on
each selected host, copy this file to the agent configuration location, then use
the official agent control command to validate/fetch/start it. Roll out to one
noncritical host first and measure overhead. Installing/configuring the agent is
not performed by this Pulumi module, and no resources should be marked healthy
until fresh metrics appear.

- Namespace: `Earthgrep/Host`; 60-second intervals (no high-resolution metrics).
- Memory: `mem_used_percent`, dimension `InstanceId`, matching the memory alarm.
- Disk: `disk_used_percent` for existing `/`, `/data`, `/mnt/index` mounts;
  device excluded, with path/filesystem dimensions retained. Do not average all
  mounts into one number. Add a specific disk alarm only after verifying its live
  dimensions; the initial alarms cover CPU, EC2 status checks and memory.
- Logs: only `/var/log/earthgrep-monitoring/health.log`, stream `{instance_id}`,
  group `/earthgrep/monitoring/health`. `host-health.sh` produces one sanitized JSON
  event per timer tick (timestamp, run ID, running/unhealthy/total container counts).
  `collection_status` reports Docker collection success separately from service
  `status`: `no_running` for zero running containers, `degraded` for an unhealthy
  container, otherwise `unknown` because no expected-service inventory is checked.
  A Docker failure sets collection to `error`, health to `unknown`, and counts to
  null. This producer never claims all intended services are healthy. Do not point
  the agent at raw app/agent traces, environment files or arbitrary Docker JSON logs.
- Retention is controlled by Pulumi, not overridden by the agent template.

CPU alarms use 3 x 5-minute periods, status-check alarms 2 x 5 minutes, memory
alarms 5 x 1 minute. Missing data stays `INSUFFICIENT_DATA` and is routed to SNS,
not treated as healthy. SNS routes alarms and medium/high GuardDuty notifications;
GuardDuty messages contain finding ID/severity/region, not raw finding bodies.
Email subscriptions are absent by default and always require recipient confirmation.

### Manual host rollout (after separate deployment review)

No script below runs automatically. On the selected EC2 host, from a reviewed,
current repository checkout, install only the dedicated health producer and agent
config. These commands do not restart the app or database containers:

```bash
sudo install -d -m 0750 /var/log/earthgrep-monitoring /opt/earthgrep/monitoring
sudo install -m 0750 infra/aws/monitoring/host-health.sh /opt/earthgrep/monitoring/host-health.sh
sudo dnf install -y amazon-cloudwatch-agent
sudo install -m 0640 infra/aws/monitoring/cloudwatch-agent.json /opt/earthgrep/monitoring/cloudwatch-agent.json
```

Create `/etc/systemd/system/earthgrep-host-health.service`:

```ini
[Unit]
Description=Earthgrep sanitized container health sample
After=docker.service
[Service]
Type=oneshot
ExecStart=/opt/earthgrep/monitoring/host-health.sh
TimeoutStartSec=20
Nice=10
```

Create `/etc/systemd/system/earthgrep-host-health.timer`:

```ini
[Unit]
Description=Earthgrep container health every minute
[Timer]
OnBootSec=60
OnUnitActiveSec=60
RandomizedDelaySec=10
[Install]
WantedBy=timers.target
```

Create `/etc/logrotate.d/earthgrep-host-health`:

```text
/var/log/earthgrep-monitoring/health.log {
    daily
    maxsize 1M
    rotate 7
    missingok
    notifempty
    compress
    delaycompress
    create 0640 root root
}
```

Then validate the script (`bash -n`), run it once, and inspect that single sanitized
event. Enable the timer and validate/start the official CloudWatch agent:

```bash
sudo bash -n /opt/earthgrep/monitoring/host-health.sh
sudo /opt/earthgrep/monitoring/host-health.sh
sudo systemctl daemon-reload
sudo systemctl enable --now earthgrep-host-health.timer
sudo /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl \
  -a fetch-config -m ec2 -c file:/opt/earthgrep/monitoring/cloudwatch-agent.json -s
```

Verify fresh metrics, stream delivery, file permissions and host overhead before
repeating on another host. The file is reopened for each sample, so log rotation
does not require restarting Docker or the health timer. To stop sampling, disable
only `earthgrep-host-health.timer`; do not stop the shared app services. Agent
rollout/rollback requires reviewing any pre-existing agent configuration first.

## Existing security services and cost

CloudTrail's basic regional management-event history already exists by default.
A persistent trail is a separate choice. Inventory account and organization trails
first; avoid paying for duplicate management-event copies. If a suitable trail
already exists, leave `monitoringCreateTrail=false`; the collector can still read
event history. The optional new trail is multi-region, management events only,
with file validation and a separate protected S3 bucket: public access blocked,
TLS required, SSE-S3 encryption, versioning, 90-day current-object expiry and
30-day noncurrent-version expiry. Delivery permissions are restricted by SourceArn.

GuardDuty has one detector per region. `existing` reads the specified detector
without modifying or importing it. `create` must only be chosen after confirming
absence. New detectors are protected from deletion and their optional paid
protection features are explicitly disabled; existing detector settings are never
changed. If your team wants this module to own an existing detector, prepare a
separate reviewed Pulumi import/change instead of flipping to `create`.

Encrypted SNS uses a customer-managed KMS key (protected, rotation enabled).
CloudWatch's key/topic permissions are account/alarm scoped. EventBridge uses a
dedicated execution role trusted only by this rule, with access to this topic and
key; it avoids unsupported SourceArn conditions on direct EventBridge-to-SNS KMS
service grants. There is no new VM or public
ingress. Costs still include KMS, custom metrics, alarms, API requests, log storage,
and any chosen GuardDuty/trail ingestion. The original $40–70/month is an estimate,
not a verified bill. Cache Cost Explorer results for at least six hours; never call
it once per dashboard refresh. Review actual spend after a limited pilot. Turning
off the feature after deployment is not a cleanup shortcut: protected security
resources intentionally block deletion and require an explicit retirement plan.

## Offline tests

```powershell
uv sync --project infra/aws --frozen
infra/aws/.venv/Scripts/python.exe -m unittest discover -s infra/aws/monitoring_infra_tests -v
```

On Linux/macOS use `infra/aws/.venv/bin/python`. These tests run the real Pulumi
Python provider constructors with a mock monitor, check generated resource inputs,
default-off behavior, account-local trust/permissions, no EC2/network mutation,
safe defaults, encryption/TLS/log integrity, missing-data alarms, and the host
agent configuration. They make no AWS calls and prove neither a live preview nor
real metric delivery. Windows sandbox policies may block Python's local event-loop
socket; run the tests in a permitted local process or test container in that case.

## References

- [CloudWatch agent configuration](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-Configuration-File-Details.html)
- [CloudTrail S3 delivery policy](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/create-s3-bucket-policy-for-cloudtrail.html)
- [CloudTrail event history](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/view-cloudtrail-events.html)
- [SNS encryption/key management](https://docs.aws.amazon.com/sns/latest/dg/sns-key-management.html)
- [Pulumi GuardDuty detector](https://www.pulumi.com/registry/packages/aws/api-docs/guardduty/detector/)
