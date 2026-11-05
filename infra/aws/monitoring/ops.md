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
   (the emails that become Grafana Admin). It creates one security group rule (Pulumi project
   `earthgrep-monitoring`, targeted), uploads a checksum-verified bundle and starts Grafana + collector on eg-data
   (capped at 0.5 + 0.25 CPU, 768 MB), then runs `live_verify.py`. It reads the Access team domain and AUD tag from
   the login redirect; if that fails, the AUD tag is in Access controls → Applications → the app → Edit →
   Additional settings, and you run it again with `MONITOR_ACCESS_TEAM=<team>.cloudflareaccess.com
   MONITOR_ACCESS_AUD=<tag>` in front.

## Day to day

- **Add or remove a person:** Zero Trust → Access controls → Applications → ops.earthgrep.com → policy
  `Earthgrep team` → edit the emails → Save. Takes effect at their next sign-in; no deploy.
- **Change the admin emails or redeploy a newer version:** step 3 again with `--replace` at the end.
- **Stop it** (frees its CPU/RAM; app, dev and the databases keep running): on eg-data
  `docker rm -f $(docker ps -aq --filter label=com.docker.compose.project=earthgrep-monitoring)`.
