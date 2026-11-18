# Cloudflare tunnel and secrets on AWS

How `app.earthgrep.com` and `dev.earthgrep.com` reach the AWS App VMs, and where their secrets live.
`earthgrep.com` itself stays the landing page on Cloudflare Pages and is not part of this.

## Routes

The existing Cloudflare tunnel **earthgrep-app** is reused (its GCP connectors are gone). Each App VM runs one
cloudflared (`infra/compose/tunnel.yml`, host network, image ≥ 2026.10.3 because of Cloudflare's October 2026
certificate change) shared by both stacks:

| Hostname | Service | Stack |
|---|---|---|
| `app.earthgrep.com` | `http://127.0.0.1:9000` | app (pinned release tag) |
| `dev.earthgrep.com` | `http://127.0.0.1:9001` | dev (newest `main`) |
| `ops.earthgrep.com` | `http://10.40.1.11:3300` | monitoring Grafana on the data box, behind Cloudflare Access (`infra/aws/monitoring/ops.md`) |

Both App VMs run the same connector token, so Cloudflare spreads requests over them and drops a VM that is down.
The old `/whoami` route is deleted. Routes are edited only in the Cloudflare dashboard, never in DNS by hand: the
tunnel route owns the `app`/`dev` CNAMEs, and the other records on earthgrep.com (iCloud Mail MX/TXT) stay untouched.

## Secrets

AWS Secrets Manager, account 094028239533, us-west-2, named `earthgrep/<scope>/<NAME>` (scope `shared`, `app` or
`dev`; `NAME` is the env var). Pulumi creates the empty containers (this thread's are in `infra/aws/keys.py`); values
are put in from the Mac with `infra/aws/put-secret.sh`, which reads them from stdin or the Keychain and never shows
them. They never pass through Pulumi state.

| Secret | Notes |
|---|---|
| `earthgrep/shared/ANTHROPIC_API_KEY` | Console key, workspace earthgrep; **expires 18 Nov 2026** |
| `earthgrep/shared/ANTHROPIC_API_KEY_FALLBACK` | second Console key (Linus's other workspace, own $200/month credit) |
| `earthgrep/shared/CLOUDFLARE_TUNNEL_TOKEN` | connector token of tunnel earthgrep-app |

The agent worker (`AnthropicLLM` in `src/agents/earthgrep_agents/backends.py`) uses the first key and switches to the
fallback when the first is rejected, out of credits, at its workspace usage limit, or still rate limited after the
SDK's retries; after 15 minutes it tries the first key again. Overload (529) and connection errors do not switch.

On a box, at boot and after a secret changes, `fetch-secrets.sh` merges secrets into a root-only env file (instance
role: `secretsmanager:GetSecretValue` on `secret:earthgrep/<scope>/*`, plus `secretsmanager:ListSecrets` for whole
scopes):

```bash
sudo infra/aws/fetch-secrets.sh /opt/earthgrep/app/.env shared/ANTHROPIC_API_KEY shared/ANTHROPIC_API_KEY_FALLBACK app
sudo infra/aws/fetch-secrets.sh /opt/earthgrep/dev/.env shared/ANTHROPIC_API_KEY shared/ANTHROPIC_API_KEY_FALLBACK dev
sudo infra/aws/fetch-secrets.sh /opt/earthgrep/tunnel.env shared/CLOUDFLARE_TUNNEL_TOKEN
sudo docker compose -p tunnel -f infra/compose/tunnel.yml --env-file /opt/earthgrep/tunnel.env up -d
```

(`shared` alone would also work for a stack, but then the tunnel token lands in the stack's env too.)

From the Mac (`aws login --profile earthgrep-mgmt` first):

```bash
infra/aws/put-secret.sh --status                                                     # which have a value
infra/aws/put-secret.sh shared/ANTHROPIC_API_KEY --keychain earthgrep-anthropic-ms2  # Keychain -> AWS, unseen
infra/aws/put-secret.sh shared/ANTHROPIC_API_KEY_FALLBACK                            # paste (hidden)
infra/aws/put-secret.sh shared/CLOUDFLARE_TUNNEL_TOKEN                               # paste (hidden)
```

Rotating the Anthropic key (`aws login --profile earthgrep-mgmt` alone first):
`infra/aws/rotate-anthropic-key.sh` (or `--fallback`). It tests the pasted key against the API, stores it, runs
`infra/aws/app/deploy.sh refresh` (both stacks re-read their secrets and restart on the same commit) and then
`deploy.sh keycheck` (each agents container calls the API; only the key's last 4 characters are shown). For any
other shared secret: `put-secret.sh`, then `deploy.sh refresh`.

## Cloudflare dashboard steps (Linus)

1. **Token into AWS.** dash.cloudflare.com → left sidebar **Networking** (top level, not under Zero Trust) →
   **Tunnels** → **earthgrep-app** → tab **Overview**. The connector command (`cloudflared ... eyJ...`) shows the
   token masked; click the copy icon next to it (copies it unmasked), then in Terminal:
   `pbpaste | grep -oE 'eyJ[A-Za-z0-9+/=_-]+' | head -1 | infra/aws/put-secret.sh shared/CLOUDFLARE_TUNNEL_TOKEN && pbcopy </dev/null`
   (extracts the token, stores it, clears the clipboard). Never click **Rotate token** unless rotating on purpose.
2. **Routes.** Same tunnel → tab **Routes**:
   - `app.earthgrep.com` → ⋯ → Edit → Service URL `http://127.0.0.1:9000` → Save;
   - **+ Add route** → **Published application** → Subdomain `dev`, Domain `earthgrep.com`, Service URL
     `http://127.0.0.1:9001` → Save (dev.* has no route since 20 Oct);
   - delete the `app.earthgrep.com/whoami` route. Leave anything for `earthgrep.com`/`www` alone (Pages landing page).
3. **Check** (after the App VMs are up): the tunnel shows status HEALTHY with 2 connectors, and
   `curl -4 https://app.earthgrep.com/health` and `curl -4 https://dev.earthgrep.com/health` answer.
