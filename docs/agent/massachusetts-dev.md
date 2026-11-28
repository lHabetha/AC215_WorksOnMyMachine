# Building the Massachusetts agent together (Linus + Nic)

Since 28 Nov 2026, Linus and Nic build the Massachusetts (MA) agent by merging to `main`. dev.earthgrep.com follows
`main` by itself, so a merge is a deploy. This page is the one place Nic (or his coding agent) needs to start.
Design and history of the agent: [D44 in `decisions.md`](../decisions.md), how a v2 message runs:
[`README.md`](README.md). Times on this page are Boston time (ET).

## 1. Access

| What | How | Status |
|---|---|---|
| GitHub | `lHabetha/WorksOnMyMachine`, login `nicbohm`, **write** | works. There is no branch protection (Free plan): "never push to `main` directly" is a team rule |
| AWS | Identity Center + Google sign-in, role `eg-admin-nic` (AdministratorAccess), CLI profile `earthgrep` ([`infra/aws/research/README.md`](../../infra/aws/research/README.md) §1-2) | works since 1 Nov |
| AWS guard | `eg-admin-nic-guard` ([`infra/aws/team.py`](../../infra/aws/team.py)): no S3 deletes or bucket deletes in `earthgrep-*`, no lifecycle expiry rules, no terminating Pulumi-managed boxes | after Linus runs `infra/aws/ops/setup-team-dev.sh` |
| dev.earthgrep.com | sign up with your own email, click "Confirm my email" in the mail, then pick **Massachusetts** in the agent picker of a new chat | open sign-up works on dev |
| Monitoring | https://ops.earthgrep.com (Cloudflare Access, you are an admin) | works |

## 2. Where things are

| Part | Path |
|---|---|
| Agent wiring (tools, area, gate G8) | `src/agents/earthgrep_agents/v2/agents.py` |
| MA prompt (added to `system.md`) | `src/agents/earthgrep_agents/v2/prompts/massachusetts.md` |
| MA tools | `v2/tools/massgis_look.py` (aerial photos), `v2/tools/parcel_info.py` (tax parcel under a point); tool docs in `v2/docs/` |
| MassGIS readers | `src/tools/earthgrep_tools/massgis.py` (web tiles), `src/search/earthgrep_search/massgis.py` (JP2 files on the search box NVMe) |
| Agent picker (UI) | `src/frontend` (composer) |
| Tests | `src/agents/tests/test_v2_agents.py`, `test_v2_gates.py` |
| Data scripts | `infra/aws/massgis/` ([README](../../infra/aws/massgis/README.md)) |

**Data.** All MassGIS aerial years (about 0.96 TB) are archived in
`s3://earthgrep-data-094028239533-usw2/massgis/raw/` (Infrequent Access) and are being copied to
`/mnt/index/massgis/raw/` on the search box NVMe (`to-nvme.sh`). `massgis_look` reads the NVMe first and MassGIS's
public tile caches second. Parcels come from MassGIS's public parcel service. It has owner names: keep those out
of prompts and answers. Attribution where shown: "MassGIS (Bureau of Geographic Information), Commonwealth of
Massachusetts".

**Your own experiment files** go to `s3://earthgrep-data-094028239533-usw2/lab/nic/`. Overwrite them if you need to.
You cannot delete in S3 (the guard). Ask Linus if something must really go.

## 3. Day-to-day workflow

1. Branch from the newest `main`, open a **draft** PR (drafts run no CI, `docs/testing.md`).
2. On your laptop: `make sync`, then `make ci-local` (or `make check` + `make test`) before you merge. GitHub Actions
   has no minutes left until 1 Dec and few after, so the local run is the check. `make up` starts the stack with a
   fake agent (no Claude calls). Real Claude calls run on dev.
3. Mark the PR ready and **squash-merge** it.
4. Within about 2 minutes the ops runner on the data box sees the new `main` and runs `deploy.sh dev <that commit>`
   (step `auto-dev-<time>-<sha>`). A deploy takes about 10 minutes. Several merges in that time give one deploy of
   the newest `main`. Merges that change only docs or non-app scripts do not redeploy (list: `DEV_PATHS` in
   `infra/aws/ops/ops-runner.sh`).
5. Check it:
   - `AWS_PROFILE=earthgrep bash infra/aws/app/deploy.sh status` shows which commit dev runs;
   - `aws --profile earthgrep s3 ls s3://earthgrep-ops-094028239533-usw2/status/ops/ | tail` and
     `aws --profile earthgrep s3 cp s3://earthgrep-ops-094028239533-usw2/status/ops/<step>.json -` show the deploy
     and its last log lines.
6. Try it on dev in a Massachusetts chat.

**Trying a branch on dev without merging** (rare): push it, then
`AWS_PROFILE=earthgrep bash infra/aws/app/deploy.sh dev HEAD` (bash: WSL or Git Bash on Windows). The next merge to
`main` replaces it. To hold dev on your branch for longer, merge a go-file whose first line is `auto-dev off`
(`infra/aws/ops/go/README.md`), and `auto-dev on` afterwards. Tell Linus when you do.

## 4. Rules

- **Never delete anything in S3.** The guard blocks most of it. Overwriting a key also destroys the old object:
  write new keys instead.
- **No release.** `deploy.sh release` (app.earthgrep.com) stays with Linus.
- **No untargeted `pulumi up`.** Preview from the newest `main`, and only `--target` the resources you add.
- **The search box (`eg-search`) serves app and dev.** A shell there can break app.earthgrep.com. Changes to
  `src/search` are not deployed by auto-dev: the search box has its own deploy (`infra/aws/search/deploy.sh`), so
  ask Linus first.
- **Keep `main` green** before the milestone cuts (MS4: Mon 1 Dec, 10 PM ET; MS5: 15 Dec). A milestone branch is a
  frozen copy of `main` at that moment. Half-built MA work on `main` is fine while the tests pass, because it only
  runs when a user picks the Massachusetts agent.
- **No hardcoded searches** (examples go in prompts and tool docs, never in code).
- **Spend:** dev uses the team's Anthropic key. Tell Linus before you start anything over about $5 a day (rough),
  such as big VMs or SageMaker. The AWS budget only sends alerts; it stops nothing.
