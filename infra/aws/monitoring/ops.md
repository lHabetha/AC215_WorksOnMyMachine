# ops.earthgrep.com: the monitoring dashboard for the team

Grafana (Nic's dashboards) on the data box, reachable at **https://ops.earthgrep.com** for everyone on an email
allowlist (teammates, mentor). Nobody needs a Cloudflare account: they type their email, get a one-time code by
mail (or use Google), and Grafana signs them in by that email. Decision D36 (`docs/decisions.md`).

```
browser ─HTTPS─> Cloudflare Access (email allowlist) ─> tunnel earthgrep-app ─> cloudflared on the App VMs
        ─> http://10.40.1.11:3300 (Grafana on eg-data; only the App VMs' security group may connect)
```

- **Two locks.** Cloudflare Access lets only allowlisted emails through. Grafana then checks the Access token itself
  (`Cf-Access-Jwt-Assertion`: signature from `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`, issuer, and
  this application's AUD tag), so a request that bypassed Access gets nothing.
- **Roles.** Everyone allowed in is a Grafana *Viewer* (all dashboards, read only); the admin emails given to
  `deploy-ops.sh` are *Admin*. Dashboards and data sources are provisioned from this repo, so nothing is lost.
- **Break glass.** Grafana's own login (user `nic`, password in `/opt/earthgrep/monitoring-secrets/grafana_password`
  on the data box) still works over SSM port forwarding to `10.40.1.11:3300`.
- **Data.** Dev only until the app database has its first release (`bundle.py --available-environments dev`).
- **Why not the app's own login:** the dashboard must keep working when the app is down, and the app/dev user
  databases are separate. Why not a second connector of the same tunnel on the data box: Cloudflare would send it
  app/dev traffic too. The route here reuses the App VMs' connectors, like `luka.earthgrep.com`.

## Setting it up (Linus, once)

Do 1 before 2, so the hostname is never reachable without Access.

1. **Access application.** dash.cloudflare.com → **Zero Trust** → **Access controls** → **Applications** →
   **Create new application** → **Self-hosted and private** → **Add public hostname**: Subdomain `ops`, Domain
   `earthgrep.com`. Under **Access policies** → **Create new policy**: name `Earthgrep team`, Action **Allow**,
   Include → **Emails** → one email per line. Login methods: **One-time PIN** (if it is not offered: Zero Trust →
   **Settings** → **Authentication** → Login methods → **Add new** → One-time PIN). Session duration 24 hours. **Create**.
2. **Tunnel route.** Left sidebar **Networking** → **Tunnels** → **earthgrep-app** → tab **Routes** →
   **+ Add route** → **Published application** → Subdomain `ops`, Domain `earthgrep.com`, Service URL
   `http://10.40.1.11:3300` → **Save**. Opening https://ops.earthgrep.com now shows the Access login page.
3. **Deploy** (Mac Terminal, in the repo on an up-to-date `main`):
   ```bash
   aws login --profile earthgrep-mgmt
   ```
   then
   ```bash
   infra/aws/monitoring/scripts/deploy-ops.sh you@example.com,nicbohm@g.harvard.edu
   ```
   (the emails that become Grafana Admin). It applies, targeted in Pulumi project `earthgrep-monitoring`, one
   security group rule and the fleet's CloudWatch agent (SSM parameter, SSM association, agent policy on the lab,
   research, history and OSM build roles), uploads a checksum-verified bundle and starts Grafana + collector on eg-data
   (capped at 0.5 + 0.25 CPU, 768 MB), then runs `live_verify.py`. It reads the Access team domain and AUD tag from
   the login redirect; if that fails, the AUD tag is in Access controls → Applications → the app → Edit →
   Additional settings, and you run it again with `MONITOR_ACCESS_TEAM=<team>.cloudflareaccess.com
   MONITOR_ACCESS_AUD=<tag>` in front.

## Fleet: every VM and bucket on one page

The home dashboard **Earthgrep / Fleet** has one row per VM tagged `Project=earthgrep` (core, lab, Anthony's
research VM, history and OSM builds while they run): state, type, vCPU, RAM size and % used, CPU %, the fullest
drive and every drive's % used and size, launch time. Cells turn orange at 70 % and red at 90 %. Below: CPU, RAM and
disk history per VM (14 days kept) and the size of every us-west-2 bucket (S3 measures once a day, 1-2 days behind).

- CPU is EC2's own metric. RAM and disk need the CloudWatch agent, which the SSM association `eg-cloudwatch-agent`
  installs on every matching VM when it registers and re-checks daily (`fleet-agent.sh`; systemd caps it at 10 % of
  one CPU and 200 MB). A new VM shows `-` for RAM/disk until then.
- The collector reads it every 5 minutes. If the collector stops, the table empties after 20 minutes instead of
  showing old numbers, and the source-health alert fires.
- Rough cost (list prices): ~5 custom metrics per VM at $0.30 each per month plus API calls, so ~$15-25/month for
  the usual fleet.

## Day to day

- **Add or remove a person:** Zero Trust → Access controls → Applications → ops.earthgrep.com → policy
  `Earthgrep team` → edit the emails → Save. Takes effect at their next sign-in; no deploy.
- **Change the admin emails or redeploy a newer version:** step 3 again with `--replace` at the end.
- **Stop it** (frees its CPU/RAM; app, dev and the databases keep running): on eg-data
  `docker rm -f $(docker ps -aq --filter label=com.docker.compose.project=earthgrep-monitoring)`.
