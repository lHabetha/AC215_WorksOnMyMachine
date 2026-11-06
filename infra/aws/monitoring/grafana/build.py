"""Generate reviewed Grafana dashboards; no source data or credentials are embedded."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = {"type": "grafana-postgresql-datasource", "uid": "${environment}"}
AWS = {"type": "grafana-postgresql-datasource", "uid": "eg-aws"}
CW = {"type": "cloudwatch", "uid": "eg-cloudwatch"}
WINDOW = "$__timeFilter(created_at)"
SOURCE_FRESHNESS = (
    "CASE WHEN s.source='cost' THEN interval '26 hours' "
    "WHEN s.source='cloudtrail' THEN interval '70 minutes' ELSE interval '20 minutes' END"
)


def sql_panel(
    title: str,
    sql: str,
    kind: str,
    x: int,
    y: int,
    w: int = 12,
    h: int = 8,
    unit: str = "short",
    datasource: dict | None = None,
    description: str = "",
    thresholds: list[dict] | None = None,
) -> dict:
    return {
        "title": title,
        "type": kind,
        "description": description,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "datasource": datasource or APP,
        "targets": [
            {
                "refId": "A",
                "datasource": datasource or APP,
                "rawQuery": True,
                "rawSql": sql,
                "format": "time_series" if kind == "timeseries" else "table",
            }
        ],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "noValue": "No data",
                "color": {"mode": "thresholds"}
                if thresholds
                else {"mode": "fixed", "fixedColor": "blue"}
                if kind == "stat"
                else {"mode": "palette-classic"},
                **({"thresholds": {"mode": "absolute", "steps": thresholds}} if thresholds else {}),
                "decimals": 2 if unit == "currencyUSD" else None,
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "orientation": "auto",
            "colorMode": "value",
            "graphMode": "area",
            "legend": {"displayMode": "list", "placement": "bottom"},
            "showHeader": True,
        },
    }


def note(title: str, text: str, y: int = 0, h: int = 3) -> dict:
    return {
        "type": "text",
        "title": title,
        "gridPos": {"x": 0, "y": y, "w": 24, "h": h},
        "options": {"mode": "markdown", "content": text},
    }


def dashboard(uid: str, title: str, panels: list[dict], app: bool = False) -> dict:
    for index, panel in enumerate(panels, 1):
        panel["id"] = index
    variables = (
        [
            {
                "name": "environment",
                "label": "Environment",
                "type": "datasource",
                "query": "grafana-postgresql-datasource",
                "regex": "/^Earthgrep (app|dev)$/",
                "current": {"text": "Earthgrep app", "value": "eg-app"},
                "refresh": 1,
            }
        ]
        if app
        else []
    )
    return {
        "uid": uid,
        "title": title,
        "tags": ["earthgrep", "monitoring"],
        "schemaVersion": 41,
        "version": 1,
        "editable": False,
        "timezone": "America/New_York",  # the team reads Boston time; never UTC (Linus, 26 Oct 2026)
        "refresh": "1m",
        "time": {"from": "now-24h", "to": "now"},
        "timepicker": {"refresh_intervals": ["1m", "5m", "15m", "1h"]},
        "templating": {"list": variables},
        "panels": panels,
        "links": [
            {"type": "dashboards", "tags": ["earthgrep"], "asDropdown": False, "includeVars": True, "keepTime": True}
        ],
    }


FLEET_FRESH = (
    "EXISTS (SELECT 1 FROM monitoring.collection_status WHERE source='fleet' AND status='ok' "
    "AND succeeded_at > now()-interval '20 minutes')"
)
LEVELS = [{"color": "green", "value": None}, {"color": "orange", "value": 70}, {"color": "red", "value": 90}]


def column(name: str, unit: str | None = None, levels: bool = False, width: int | None = None) -> dict:
    """Per-column table settings: unit, a green/orange/red cell at 70/90 %, width."""
    properties: list[dict] = []
    if unit:
        properties.append({"id": "unit", "value": unit})
    if levels:
        properties += [
            {"id": "color", "value": {"mode": "thresholds"}},
            {"id": "thresholds", "value": {"mode": "absolute", "steps": LEVELS}},
            {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
            {"id": "decimals", "value": 0},
        ]
    if width:
        properties.append({"id": "custom.width", "value": width})
    return {"matcher": {"id": "byName", "options": name}, "properties": properties}


def fleet_dashboard(banner: str) -> dict:
    """One view of every project VM (CPU, RAM, disk per drive) and every bucket's size."""
    vms = sql_panel(
        "Every VM in the project",
        "WITH latest AS (SELECT DISTINCT ON (instance_id,metric,path) instance_id,metric,path,value "
        "FROM monitoring.fleet_samples WHERE sampled_at > now()-interval '20 minutes' "
        "ORDER BY instance_id,metric,path,sampled_at DESC), "
        "disks AS (SELECT u.instance_id,max(u.value) AS fullest,string_agg(u.path||' '||round(u.value::numeric)"
        "||'% of '||coalesce(round((t.value/1e9)::numeric)::text,'?')||' GB',', ' ORDER BY u.path) AS drives "
        "FROM latest u LEFT JOIN latest t ON t.instance_id=u.instance_id AND t.path=u.path "
        "AND t.metric='disk_total_bytes' WHERE u.metric='disk_used_percent' GROUP BY u.instance_id) "
        'SELECT i.name AS "VM",i.state AS "State",i.instance_type AS "Type",i.vcpus AS "vCPU",'
        'round(i.memory_mib/1024.0,1) AS "RAM GiB",cpu.value AS "CPU %",mem.value AS "RAM used %",'
        'round((i.memory_mib/1024.0*mem.value/100)::numeric,1) AS "RAM used GiB",'
        'd.fullest AS "Fullest disk %",d.drives AS "Disks",i.launched_at AS "Launched",'
        'i.instance_id AS "Instance" FROM monitoring.fleet_instances i '
        "LEFT JOIN latest cpu ON cpu.instance_id=i.instance_id AND cpu.metric='cpu_percent' "
        "LEFT JOIN latest mem ON mem.instance_id=i.instance_id AND mem.metric='mem_used_percent' "
        f"LEFT JOIN disks d ON d.instance_id=i.instance_id WHERE {FLEET_FRESH} "
        "ORDER BY i.state<>'running',i.name",
        "table",
        0,
        8,
        24,
        10,
        datasource=AWS,
        description="Latest 5-minute values. RAM and disk come from the CloudWatch agent, which installs itself "
        "on every VM tagged Project=earthgrep within a day of it starting; blank means no agent data yet.",
    )
    vms["fieldConfig"]["overrides"] = [
        column("CPU %", "percent", levels=True, width=80),
        column("RAM used %", "percent", levels=True, width=100),
        column("Fullest disk %", "percent", levels=True, width=110),
        column("Disks", width=380),
        column("vCPU", width=60),
        column("RAM GiB", width=80),
        column("RAM used GiB", width=110),
    ]
    vms["fieldConfig"]["defaults"].update(decimals=None, noValue="-")
    buckets = sql_panel(
        "Buckets (S3, us-west-2)",
        'SELECT bucket AS "Bucket",sum(size_bytes) AS "Size",max(object_count) AS "Objects",'
        "string_agg(storage_type||' '||pg_size_pretty(size_bytes::bigint),', ' ORDER BY size_bytes DESC) "
        'FILTER (WHERE size_bytes IS NOT NULL) AS "By storage class",max(measured_at) AS "Measured" '
        f"FROM monitoring.bucket_sizes WHERE {FLEET_FRESH} GROUP BY bucket ORDER BY 2 DESC NULLS LAST",
        "table",
        0,
        34,
        24,
        8,
        datasource=AWS,
        description="S3 reports bucket size once a day, so 'Measured' lags by one to two days.",
    )
    buckets["fieldConfig"]["overrides"] = [column("Size", "bytes", width=110), column("Objects", "short", width=100)]

    def trend(title: str, metric: str, label: str, x: int, y: int) -> dict:
        panel = sql_panel(
            title,
            f"SELECT sampled_at AS time,{label} AS metric,value FROM monitoring.fleet_samples "
            f"WHERE metric='{metric}' AND $__timeFilter(sampled_at) ORDER BY 1",
            "timeseries",
            x,
            y,
            unit="percent",
            datasource=AWS,
            thresholds=LEVELS,
        )
        panel["fieldConfig"]["defaults"]["color"] = {"mode": "palette-classic"}
        panel["fieldConfig"]["defaults"]["min"] = 0
        panel["fieldConfig"]["defaults"]["max"] = 100
        return panel

    def side_note(title: str, text: str) -> dict:
        panel = note(title, text, 26, 8)
        panel["gridPos"].update(x=12, w=12)
        return panel

    return dashboard(
        "eg-fleet",
        "Earthgrep / Fleet",
        [
            note(
                "Fleet",
                banner + " Every VM tagged Project=earthgrep (core, lab, research, history builds) and every "
                "bucket, refreshed every 5 minutes. Green under 70 %, orange 70-90 %, red above 90 %.",
            ),
            sql_panel(
                "VMs running",
                f"SELECT count(*) AS running FROM monitoring.fleet_instances WHERE state='running' AND {FLEET_FRESH}",
                "stat",
                0,
                3,
                6,
                5,
                datasource=AWS,
            ),
            sql_panel(
                "vCPUs running",
                f"SELECT sum(vcpus) AS vcpus FROM monitoring.fleet_instances WHERE state='running' AND {FLEET_FRESH}",
                "stat",
                6,
                3,
                6,
                5,
                datasource=AWS,
            ),
            sql_panel(
                "RAM running (GiB)",
                "SELECT round(sum(memory_mib)/1024.0) AS gib FROM monitoring.fleet_instances "
                f"WHERE state='running' AND {FLEET_FRESH}",
                "stat",
                12,
                3,
                6,
                5,
                datasource=AWS,
            ),
            sql_panel(
                "Stored in buckets",
                f"SELECT sum(size_bytes) AS bytes FROM monitoring.bucket_sizes WHERE {FLEET_FRESH}",
                "stat",
                18,
                3,
                6,
                5,
                unit="bytes",
                datasource=AWS,
            ),
            vms,
            trend("CPU % per VM", "cpu_percent", "name", 0, 18),
            trend("RAM used % per VM", "mem_used_percent", "name", 12, 18),
            trend("Disk used % per drive", "disk_used_percent", "name||' '||path", 0, 26),
            side_note(
                "Where the numbers come from",
                "CPU: EC2's own CPUUtilization. RAM and disk: CloudWatch agent (namespace Earthgrep/Host), "
                "installed by the SSM association eg-cloudwatch-agent, capped at 10 % of one CPU and 200 MB. "
                "Buckets: S3 daily storage metrics. Collected by the monitoring collector into the "
                "earthgrep_monitoring database; samples are kept 14 days. Older per-instance graphs: "
                "Earthgrep / Hosts.",
            ),
            buckets,
        ],
    )


def build(destination: Path = ROOT / "dashboards", demo: bool = False) -> None:
    """Write deterministic JSON, optionally marked as isolated synthetic test data."""
    banner = (
        "**LOCAL FIXTURES · SYNTHETIC DATA.** This is an isolated test stack, not live Earthgrep. "
        "No AWS credentials are used and no notifications are sent."
        if demo
        else "**TEAM OPERATIONS · BOSTON TIME.** Read-only views; no raw prompts, emails, secrets or traces. "
        "App/dev are separate sources. A query failure is not a healthy zero."
    )
    operations = dashboard(
        "eg-operations",
        "Earthgrep / Operations",
        [
            note(
                "Source and interpretation",
                banner + " Jobs cover 31 days. V1 is logged only after completion; "
                "active counts describe v2 only. These are agent jobs, not necessarily geographic searches.",
            ),
            sql_panel(
                "Jobs in selected window",
                f"SELECT count(*) AS jobs FROM monitoring.jobs WHERE {WINDOW}",
                "stat",
                0,
                3,
                6,
                4,
            ),
            sql_panel(
                "Active v2 jobs now",
                "SELECT count(*) AS active FROM monitoring.jobs WHERE harness='v2' AND status IN ('queued','running')",
                "stat",
                6,
                3,
                6,
                4,
            ),
            sql_panel(
                "Failure rate · completed jobs",
                "SELECT 100.0 * count(*) FILTER (WHERE status='failed') / "
                "NULLIF(count(*) FILTER (WHERE status IN ('done','failed')),0) AS failure_rate "
                f"FROM monitoring.jobs WHERE {WINDOW}",
                "stat",
                12,
                3,
                6,
                4,
                "percent",
                thresholds=[
                    {"color": "green", "value": None},
                    {"color": "yellow", "value": 5},
                    {"color": "red", "value": 20},
                ],
            ),
            sql_panel(
                "P95 duration · finished jobs",
                "SELECT percentile_cont(0.95) WITHIN GROUP "
                f"(ORDER BY duration_ms) AS p95 FROM monitoring.jobs WHERE {WINDOW} "
                "AND status IN ('done','failed','cancelled')",
                "stat",
                18,
                3,
                6,
                4,
                "ms",
            ),
            sql_panel(
                "Jobs over time",
                "SELECT $__timeGroupAlias(created_at,'5m'), status AS metric, count(*) AS value "
                f"FROM monitoring.jobs WHERE {WINDOW} GROUP BY 1,2 ORDER BY 1",
                "timeseries",
                0,
                7,
            ),
            sql_panel(
                "Status and harness",
                f"SELECT harness,status,count(*) AS jobs FROM monitoring.jobs WHERE {WINDOW} GROUP BY 1,2 ORDER BY 1,2",
                "table",
                12,
                7,
            ),
            sql_panel(
                "Recent jobs · identifiers only",
                "SELECT created_at,job_id,harness,status,user_key,duration_ms,cost_usd,cost_known "
                f"FROM monitoring.jobs WHERE {WINDOW} ORDER BY created_at DESC LIMIT 100",
                "table",
                0,
                15,
                24,
                9,
            ),
        ],
        app=True,
    )
    costs = dashboard(
        "eg-costs",
        "Earthgrep / Costs",
        [
            note(
                "Cost semantics",
                banner + " LLM spend uses the append-only v2 ledger plus non-overlapping v1 rows. "
                "Cost views retain 93 days. AWS cost is cached daily, includes today's bucket if available, "
                "and may be estimated; it is not a live bill. "
                "User keys are pseudonymous, not names. Unknown cost is not free.",
            ),
            sql_panel(
                "LLM spend · selected window",
                f"SELECT sum(cost_usd) AS spend FROM monitoring.cost_events WHERE {WINDOW}",
                "stat",
                0,
                3,
                8,
                4,
                "currencyUSD",
            ),
            sql_panel(
                "Jobs with unknown cost",
                f"SELECT count(*) AS unknown_cost FROM monitoring.jobs WHERE {WINDOW} AND NOT cost_known",
                "stat",
                8,
                3,
                8,
                4,
                thresholds=[{"color": "blue", "value": None}, {"color": "yellow", "value": 1}],
            ),
            sql_panel(
                "AWS month to date · cached estimate",
                "SELECT sum(amount_usd) AS spend FROM monitoring.aws_cost "
                "WHERE date >= date_trunc('month',current_date)::date AND date <= current_date "
                "AND EXISTS (SELECT 1 FROM monitoring.collection_status WHERE source='cost' AND status='ok' "
                "AND succeeded_at > now()-interval '26 hours')",
                "stat",
                16,
                3,
                8,
                4,
                "currencyUSD",
                AWS,
            ),
            sql_panel(
                "LLM spend over time",
                "SELECT $__timeGroupAlias(created_at,'1h'), harness AS metric,sum(cost_usd) AS value "
                f"FROM monitoring.cost_events WHERE {WINDOW} GROUP BY 1,2 ORDER BY 1",
                "timeseries",
                0,
                7,
                unit="currencyUSD",
            ),
            sql_panel(
                "Spend by purpose and model",
                "SELECT purpose,model,sum(cost_usd) AS spend "
                f"FROM monitoring.cost_events WHERE {WINDOW} GROUP BY 1,2 ORDER BY 3 DESC",
                "table",
                12,
                7,
                unit="currencyUSD",
            ),
            sql_panel(
                "Spend by user key · top 50",
                f"SELECT user_key,sum(cost_usd) AS spend FROM monitoring.cost_events WHERE {WINDOW} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 50",
                "table",
                0,
                15,
                unit="currencyUSD",
            ),
            sql_panel(
                "AWS cost cache · freshness",
                "SELECT source,status,attempted_at,succeeded_at,error_code,"
                "extract(epoch FROM now()-succeeded_at)/3600 AS age_hours FROM monitoring.collection_status "
                "WHERE source='cost'",
                "table",
                12,
                15,
                datasource=AWS,
            ),
        ],
        app=True,
    )
    security = dashboard(
        "eg-security",
        "Earthgrep / Security and source health",
        [
            note(
                "Security interpretation",
                banner + " Findings are signals for investigation, not proof of misuse. "
                "Missing, disabled, stale and failed collection are displayed separately from zero findings. "
                "Freshness limits: GuardDuty and fleet 20 min, CloudTrail 70 min, cost 26 h. "
                "No raw CloudTrail events, IP addresses, query text or identities are exposed.",
            ),
            sql_panel(
                "Collection health · authoritative",
                "SELECT s.source, CASE WHEN c.source IS NULL THEN 'missing' "
                "WHEN c.status <> 'ok' THEN c.status WHEN c.succeeded_at IS NULL THEN 'missing' "
                f"WHEN c.succeeded_at < now() - {SOURCE_FRESHNESS} THEN 'stale' ELSE 'ok' END AS health,"
                "c.attempted_at,c.succeeded_at,c.error_code FROM "
                "(VALUES ('cost'),('guardduty'),('cloudtrail'),('fleet')) s(source) "
                "LEFT JOIN monitoring.collection_status c ON c.source=s.source ORDER BY 1",
                "table",
                0,
                3,
                24,
                6,
                datasource=AWS,
            ),
            sql_panel(
                "GuardDuty findings · last successful fresh collection",
                "SELECT severity,finding_count FROM monitoring.security_counts "
                "WHERE EXISTS (SELECT 1 FROM monitoring.collection_status WHERE source='guardduty' AND status='ok' "
                "AND succeeded_at > now()-interval '20 minutes') ORDER BY CASE severity WHEN 'critical' THEN 0 "
                "WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END",
                "table",
                0,
                9,
                datasource=AWS,
            ),
            sql_panel(
                "Management event counts · recent collection",
                "SELECT event_source,event_name,event_count,period_start "
                "FROM monitoring.audit_counts WHERE EXISTS (SELECT 1 FROM monitoring.collection_status "
                "WHERE source='cloudtrail' AND status='ok' AND succeeded_at > now()-interval '70 minutes') "
                "ORDER BY event_count DESC LIMIT 50",
                "table",
                12,
                9,
                datasource=AWS,
            ),
            note(
                "Scope and escalation",
                "CloudTrail management history is regional and is not a complete application-access audit. "
                "Open AWS for full investigation using your own identity. "
                "Search-content classification, Cloudflare request "
                "analytics and Security Hub are deliberately not wired in this first version. Infrastructure alarms "
                "are defined in Pulumi; local tests never send email.",
                17,
                4,
            ),
        ],
    )
    hosts = dashboard(
        "eg-hosts",
        "Earthgrep / Hosts",
        [
            note(
                "Host metrics",
                banner + " Select an EC2 instance ID. Memory/disk come from the CloudWatch agent "
                "(all VMs at once: Earthgrep / Fleet). "
                "Local preview has no AWS credentials: CloudWatch panels will show an unavailable/error state, "
                "not fabricated metrics.",
            )
        ],
    )
    hosts["templating"]["list"] = [
        {
            "name": "instance_id",
            "label": "EC2 instance ID",
            "type": "textbox",
            "current": {"text": "set-instance-id", "value": "set-instance-id"},
        }
    ]
    for i, (title, namespace, metric, unit) in enumerate(
        [
            ("CPU utilization", "AWS/EC2", "CPUUtilization", "percent"),
            ("Memory used", "Earthgrep/Host", "mem_used_percent", "percent"),
            ("Root disk used", "Earthgrep/Host", "disk_used_percent", "percent"),
            ("EC2 status checks failed", "AWS/EC2", "StatusCheckFailed", "short"),
        ]
    ):
        hosts["panels"].append(
            {
                "id": i + 2,
                "title": title,
                "type": "timeseries",
                "datasource": CW,
                "gridPos": {"x": (i % 2) * 12, "y": 3 + (i // 2) * 8, "w": 12, "h": 8},
                "fieldConfig": {"defaults": {"unit": unit, "noValue": "No data"}, "overrides": []},
                "targets": [
                    {
                        "refId": "A",
                        "datasource": CW,
                        "region": "us-west-2",
                        "namespace": namespace,
                        "metricName": metric,
                        "dimensions": {
                            "InstanceId": ["$instance_id"],
                            **({"path": ["/"]} if metric == "disk_used_percent" else {}),
                        },
                        "statistic": "Average",
                        "period": "300",
                        "matchExact": False,
                        "queryMode": "Metrics",
                        "metricQueryType": 0,
                        "metricEditorMode": 0,
                    }
                ],
            }
        )
    fleet = fleet_dashboard(banner)
    destination.mkdir(parents=True, exist_ok=True)
    for item in [fleet, operations, costs, security, hosts]:
        if item["uid"] in {"eg-fleet", "eg-costs", "eg-security", "eg-hosts"}:
            # Keep the longer source/freshness explanation visible at laptop widths.
            item["panels"][0]["gridPos"]["h"] = 5
            for panel in item["panels"][1:]:
                panel["gridPos"]["y"] += 2
        (destination / f"{item['uid']}.json").write_text(json.dumps(item, indent=2) + "\n", encoding="utf-8")
    alert_rules = []
    for uid, title, source, statement, threshold in [
        (
            "eg-app-failures",
            "App failures above 20% with at least 5 finished jobs",
            "eg-app",
            "SELECT CASE WHEN count(*) FILTER (WHERE status IN ('done','failed')) >= 5 "
            "THEN 100.0*count(*) FILTER (WHERE status='failed') / "
            "NULLIF(count(*) FILTER (WHERE status IN ('done','failed')),0) ELSE 0 END AS value "
            "FROM monitoring.jobs WHERE created_at > now()-interval '15 minutes'",
            20,
        ),
        (
            "eg-app-spend",
            "App LLM spend above 10 USD in one hour",
            "eg-app",
            "SELECT coalesce(sum(cost_usd),0)::float8 AS value FROM monitoring.cost_events "
            "WHERE created_at > now()-interval '1 hour'",
            10,
        ),
        (
            "eg-source-health",
            "AWS collector missing stale or failed",
            "eg-aws",
            "SELECT count(*)::float8 AS value FROM (VALUES ('cost'),('guardduty'),('cloudtrail'),('fleet')) s(source) "
            "LEFT JOIN monitoring.collection_status c ON c.source=s.source WHERE c.source IS NULL OR "
            "c.status='error' OR (c.status='ok' AND (c.succeeded_at IS NULL OR c.succeeded_at < now()- "
            f"{SOURCE_FRESHNESS}))",
            0,
        ),
    ]:
        alert_rules.append(
            {
                "uid": uid,
                "title": title,
                "condition": "B",
                "for": "5m",
                "noDataState": "NoData",
                "execErrState": "Error",
                "isPaused": False,
                "labels": {"earthgrep": "monitoring"},
                "annotations": {
                    "summary": title,
                    "description": "Initial proposed threshold. Notifications muted pending team review.",
                },
                "data": [
                    {
                        "refId": "A",
                        "relativeTimeRange": {"from": 900, "to": 0},
                        "datasourceUid": source,
                        "model": {
                            "refId": "A",
                            "rawQuery": True,
                            "rawSql": statement,
                            "format": "table",
                            "datasource": {"type": "grafana-postgresql-datasource", "uid": source},
                        },
                    },
                    {
                        "refId": "B",
                        "relativeTimeRange": {"from": 0, "to": 0},
                        "datasourceUid": "__expr__",
                        "model": {
                            "refId": "B",
                            "type": "threshold",
                            "expression": "A",
                            "conditions": [
                                {
                                    "evaluator": {"type": "gt", "params": [threshold]},
                                    "operator": {"type": "and"},
                                    "query": {"params": ["B"]},
                                    "reducer": {"type": "last"},
                                }
                            ],
                        },
                    },
                ],
            }
        )
    alerts = {
        "apiVersion": 1,
        "groups": [
            {"orgId": 1, "name": "earthgrep-review", "folder": "Earthgrep", "interval": "1m", "rules": alert_rules}
        ],
        "contactPoints": [
            {
                "orgId": 1,
                "name": "eg-review-only",
                "receivers": [
                    {
                        "uid": "eg-review-only",
                        "type": "webhook",
                        "disableResolveMessage": True,
                        "settings": {"url": "http://127.0.0.1:9/discard"},
                    }
                ],
            }
        ],
        "muteTimes": [{"orgId": 1, "name": "eg-review-only", "time_intervals": [{"weekdays": ["sunday:saturday"]}]}],
        "policies": [
            {
                "orgId": 1,
                "receiver": "eg-review-only",
                "group_by": ["grafana_folder", "alertname"],
                "routes": [
                    {
                        "receiver": "eg-review-only",
                        "object_matchers": [["earthgrep", "=", "monitoring"]],
                        "mute_time_intervals": ["eg-review-only"],
                    }
                ],
            }
        ],
    }
    alert_dir = ROOT / "provisioning/alerting"
    alert_dir.mkdir(parents=True, exist_ok=True)
    (alert_dir / "rules.yml").write_text(json.dumps(alerts, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    build()
