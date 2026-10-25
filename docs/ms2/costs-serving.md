# MS2 costs: serving VMs

Companion to `costs.md` (the index build, PR #12). It is a separate file so the two PRs don't both add `costs.md`;
merge the two after both PRs land. Setup and layout: [infra/README.md](../../infra/README.md).

Prices are on-demand list prices for us-central1 [calc]. Sustained-use discounts (N2D) lower the monthly bill
somewhat; E2 gets none.

| VM | Type | Created / started (UTC) | $/h | Notes |
|---|---|---|---|---|
| `eg-core` | n2d-standard-8 (8 vCPU, 32 GB) + 2×375 GB local NVMe SSD + 100 GB pd-balanced | 2026-10-20 02:22:53 / 02:23:00 | 0.338 + 0.082 + 0.014 = **0.435** | holds Redis, Postgres, the index copy, search |
| `eg-app-1` | e2-standard-2 (2 vCPU, 8 GB) + 20 GB pd-balanced | 2026-10-20 02:23:02 / 02:23:11 | 0.067 + 0.003 = **0.070** | api, agents, tunnel |
| `eg-app-2` | e2-standard-2 + 20 GB pd-balanced | 2026-10-20 02:23:14 / 02:23:23 | **0.070** | same |
| 3 ephemeral external IPv4 | outbound only (no inbound rule) | with the VMs | 3 × 0.005 = **0.015** | |
| **Total** | | | **≈ 0.59/h ≈ $14.2/day** | cap: $15/day |

Geo VM (PostGIS with US OpenStreetMap, [geo.md](geo.md)), approved separately with a cap of $15/day:

| VM | Type | Created / started (UTC) | $/h | Notes |
|---|---|---|---|---|
| `eg-geo` | n2d-standard-8 + 50 GB pd-balanced boot + external IPv4 | 2026-10-20 06:29:58 / 06:30:06 | 0.338 + 0.007 + 0.005 = **0.350** | on-demand |
| `eg-geo-data` | 500 GB pd-ssd, persistent (`auto-delete=no`) | 2026-10-20 06:29:55 | **0.116** | $0.17/GiB-month |
| **Total eg-geo** | | | **≈ 0.466/h ≈ $11.2/day** | stopped: disks only, ≈ $2.95/day |

GCS: `gs://earthgrep-dev-layers/osm/us-20261018/` holds the 11.4 GiB extract and its manifest (≈ $0.23/month).

Not counted above, all small at MS2 traffic:

- **Egress** to Cloudflare (tunnel) and Anthropic: internet egress ~$0.12/GB.
- **Backups:** `gs://earthgrep-dev-layers/backups/postgres/` (KB-sized dumps).
- **Copying the index into the VM** (same region): free. It runs on every boot after a stop, because local SSD is wiped.
- **Logging and monitoring:** only Google's default agent-less metrics; no Ops Agent is installed.

Index copy at the first boot: 385,535,712,425 bytes in 477.8 s (807 MB/s), sizes of all 100 shard files and the
sha256 of six files checked (`docs/ms2/logs/infra-index-copy.txt`).

Stopping ends the VM and IP charges. Stop the Core VM with `--discard-local-ssd=true`: the next boot copies the
index again, and the local SSD is no longer billed. (`--discard-local-ssd=false` keeps the data and keeps billing.)
Then only the boot disks keep costing: 100 + 2 × 20 GB pd-balanced ≈ $0.019/h ≈ $14/month.
