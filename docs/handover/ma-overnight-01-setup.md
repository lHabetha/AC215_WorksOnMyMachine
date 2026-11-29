# Overnight Massachusetts agent, part 1: context and setup

Written 29 Nov 2026, about 1:30 AM Boston time (ET), for a Claude Code session that runs on Linus's Mac with bypass
permissions, in his checkout of the Earthgrep repo. Read this file first. Then read part 2
([`ma-overnight-02-goal.md`](ma-overnight-02-goal.md), the short `/goal` prompt) and part 3
([`ma-overnight-03-brief.md`](ma-overnight-03-brief.md), the full brief), which say what to build. Do the three setup steps in
section 5 before any product work.

Everything here was true when it was written. Check live state yourself before you act on it.

## 1. Who you work for, and the rules

Linus owns the project (GitHub `lHabetha`). He wants you to work all night without him. He does not click through UI
and does not test: you test everything yourself, on dev, with your own test account. He helps once at the start with
the AWS login. After that, ask him for nothing unless you are fully blocked, and then write the ask at the top of
your morning report (part 3, section 7).

Give every time in Boston time (ET), never UTC.

**What you may do without asking.** Linus gave blanket approval for in-scope work: branches, PRs, squash merges to
`main`, dev deploys, search box deploys, test accounts on dev, Anthropic API calls, and temporary extra compute. You
may start a bigger VM or a GPU box for a day or two if it helps, inside the AWS quotas and the budget (section 8).

**Hard rules.** Each one comes from something that went wrong before or from a firm decision by Linus.

- **Never delete anything in S3.** That covers objects, prefixes, buckets and lifecycle expiry rules. Overwriting a key
  also destroys the old object, so write new keys instead. Never delete data on the search box NVMe except through
  the existing scripts.
- **Never print a secret.** That covers API keys, tokens and passwords, in the terminal, in logs, in files, commits,
  PR text and screenshots. Read secrets into variables or into files with mode 600, outside the repo.
- **Pulumi:** never run an untargeted `pulumi up`, and never run Pulumi from a stale checkout. Preview from the newest
  `main`, and `--target` only the resources you add. Linus's checkout has an uncommitted local change in
  `infra/aws/pipeline/stack/Pulumi.prod.yaml`. Leave it alone: do not commit it, revert it or stash it, and keep it
  out of every Pulumi run.
- **Only AWS account `094028239533`** ("Earthgrep Management Account"), region `us-west-2`. Never use the default
  profile `cs2680-cli` (Linus's personal account 5085...). The repo scripts refuse any other account; keep that check
  in new scripts.
- **No release.** `infra/aws/app/deploy.sh release` (app.earthgrep.com) stays with Linus. You work on dev.
- **No hardcoded searches** in code (the only exception is an old Waldo easter egg). Examples go in prompts, tool docs
  and tests.
- **Results over precision.** Never make a filter so strict that the map or list goes empty. Rank and label
  confidence instead of hiding results.
- **No owner names.** The MassGIS parcel layer has owner fields (`OWNER1` and others). Never read them into prompts,
  answers, logs, screenshots or the UI.
- **Git:** work targets `main`, through PRs. Open PRs as drafts, run `make ci-local` (or `make check` and `make test`)
  before you merge, then mark ready and squash-merge. No force-push to `main`, no direct pushes to `main`. Milestone
  branches (`milestone2`, `milestone3`, ...) are frozen: never push to them. MS4 is cut from `main` on Mon 1 Dec at
  10 PM ET, so `main` must stay green.
- **Imagery licences:** build this product on MassGIS imagery, which has no use restrictions. Do not build it on
  Esri, Google or Mapbox imagery: their terms limit image analysis and ML.

## 2. What Earthgrep is

Earthgrep is a search engine for the physical world (Harvard AC215, team "Works on my Machine": Linus, Luca Grossmann,
Anthony Sciola, Alvin Ekelund, Nic Bohm). A user types "solar farms in Arizona" and gets a map of places. Under the
hood it searches Google's AlphaEarth satellite embeddings (64 numbers per 10 m pixel per year, 2017 to 2025) through a
k-means cluster index at 40 m, with an agent on the Claude API that plans the search, finds examples (OSM, Wikidata,
web), refines with a small logistic regression, and checks candidates on aerial or satellite images with Haiku.

**Your product is different.** It uses MassGIS aerial photos of Massachusetts and the tax parcel layer. It does not
need the AlphaEarth embeddings at all. It lives inside the same app and the same repo so it can reuse accounts, the
API, deploys and the UI shell.

Good starting docs, in this order: `CLAUDE.md` (repo rules and commands), `docs/README.md` (index of docs),
`docs/agent/massachusetts-dev.md` (the Massachusetts agent guide), `docs/agent/README.md` (how an agent message
runs), `docs/decisions.md` D44 to D46, `infra/aws/README.md`, `infra/aws/massgis/README.md`, `docs/testing.md`.

## 3. What runs where (29 Nov 2026)

| Part | Where | Notes |
|---|---|---|
| dev.earthgrep.com | k3s cluster on the two App VMs `eg-app-1` (10.40.1.21, server) and `eg-app-2` (agent), namespace `eg-dev` | `api` (FastAPI, also serves the built React app) and `agents` (arq workers running the agent loop). Your playground |
| app.earthgrep.com | the same App VMs, Docker compose | the public app. Hands off |
| Search box `eg-search` (10.40.1.10) | one big EC2 box with a 7.5 TB instance-store NVMe at `/mnt/index` | search service on `127.0.0.1:9201`, token gate on `10.40.1.10:9200`. Serves app AND dev. Also serves MassGIS photos: `POST /v1/massgis/chip`, `GET /v1/massgis` |
| Data box `eg-data` (10.40.1.11) | EC2 | Postgres 5432 (app DB, `earthgrep_dev` for dev), Redis 6379, OSM PostGIS 5433, the ops runner, the recluster runner, Grafana |
| Data bucket | `s3://earthgrep-data-094028239533-usw2/` | about 35 TB; MassGIS archive under `massgis/raw/` |
| Ops bucket | `s3://earthgrep-ops-094028239533-usw2/` (versioned) | backups, traces, logs, ops status JSON |
| Secrets | AWS Secrets Manager, `earthgrep/<shared|app|dev>/<NAME>` | `earthgrep/shared/ANTHROPIC_API_KEY` and `..._FALLBACK` among them |
| Public entry | Cloudflare tunnel `earthgrep-app` | app -> :9000, dev -> :9001, ops.earthgrep.com -> Grafana |

There is no SSH. Shell access to a box is SSM (`aws ssm start-session --target <instance-id>`) or SSM Run Command,
which is what the repo scripts use.

**How a merge reaches dev.** The ops runner on the data box checks `main` every couple of minutes. When a merge
changes a file dev is built from (`DEV_PATHS` in `infra/aws/ops/ops-runner.sh`: `src`, `infra/compose`, `infra/k8s`,
`infra/aws/app`, `pyproject.toml`, `uv.lock`), it runs `deploy.sh dev <sha>` by itself (step
`auto-dev-<time>-<sha>`). A deploy takes about 4 to 10 minutes. Changes under `src/search` also need a search box
deploy, which auto-dev does not do (section 6).

**Status:** `bash infra/aws/app/deploy.sh status` (which commit dev runs), `bash infra/aws/search/deploy.sh status`
(search box commit, containers, `/health`), and the ops runner steps in
`s3://earthgrep-ops-094028239533-usw2/status/ops/<step>.json` (state and last log lines). The same runner data is at
`GET https://dev.earthgrep.com/api/v1/ops/status` for dev admins.

**Ops go-files.** A merged file `infra/aws/ops/go/<step>` makes the ops runner run its first line once, from an
allowlist (`infra/aws/ops/go/README.md`). You have AWS yourself, so you rarely need these; they are how cloud
sessions without AWS deploy.

## 4. The Massachusetts agent and the MassGIS data today

**What exists (built 26 to 28 Nov, D44).** A chat can use the `massachusetts` agent instead of the default one: the
composer has an agent picker, and the first message fixes the chat's agent (`chats.agent`). That agent is the normal
search agent plus two tools:

- `massgis_look` (`src/agents/earthgrep_agents/v2/tools/massgis_look.py`, doc `v2/docs/massgis_look.md`): MassGIS
  aerial photos of up to 4 points for up to 4 flight years. It asks the search box NVMe first
  (`src/search/earthgrep_search/massgis.py`, JP2 read in place through GDAL `/vsizip/`), and MassGIS's public web
  tiles second (`src/tools/earthgrep_tools/massgis.py`).
- `parcel_info` (`v2/tools/parcel_info.py`): the tax parcel under a point or at a street address, with assessor values
  (`BLD_AREA`, `RES_AREA`, `STORIES`, `YEAR_BUILT`, `USE_CODE`, `BLDG_VAL`, `LAND_VAL`, `OTHER_VAL`, `TOTAL_VAL`,
  `FY`, last sale, zoning). It queries MassGIS's public parcel FeatureServer, which is slow (often 30 to 60 s).

Prompt addendum: `v2/prompts/massachusetts.md` (draft). Gate G8 keeps the agent inside Massachusetts. Tests:
`src/agents/tests/test_v2_agents.py`, `test_v2_gates.py`. Dev tests passed on 28 Nov ("740 Main St, Harwich": parcel
plus 2019 and 2025 photos, about 65 to 117 s, $0.12). Nic Bohm also works on this agent through `main`; check open
PRs and recent merges so you do not collide.

The existing agent is a chat that looks at a few points. Part 2 asks for a different product. You may reuse any of
this, or none of it.

**Known gap: address lookup.** On 28 Nov, `parcel_info` found 0 parcels for "740 Main St", Harwich, and 1 parcel for
"740 Main Street". `site_addr()` in `src/tools/earthgrep_tools/massgis.py` shortens STREET to ST before an exact match
and a prefix match on `SITE_ADDR`, and some towns store the full word. Address search in your product must find a
property however the user writes the address.

**MassGIS aerial photos.** All spring flights (March to April, leaves off), north up. "No restrictions apply" per
MassGIS's pages for 2019 to 2025. Attribution wherever shown: "MassGIS (Bureau of Geographic Information),
Commonwealth of Massachusetts".

| Set (`infra/aws/massgis/years.txt`) | Year | Size | Resolution |
|---|---|---|---|
| `coq2025_jp2` | 2025 | 245 GB, 12,349 files | 15 cm, **7.5 cm on Cape Cod**, JPEG 2000, RGB + NIR |
| `coq2023_15cm_jp2` | 2023 | 205 GB | 15 cm, RGB + NIR |
| `coq2021_15cm_jp2` | 2021 | 203 GB | 15 cm, RGB + NIR |
| `coq2019_15cm_jp2` | 2019 | 135 GB | 15 cm, RGB + NIR |
| `coq2013_30cm_jp2` | 2013/14 | 52 GB | 30 cm |
| `coq2008_30cm_sid`, `coq2008_15cm_sid` | 2008/09 | 73 GB | 30 cm (15 cm in some towns), MrSID |
| `coq2005_hm_jp2_lossy`, `coq2001_hm_sid`, `bwoq90s_hm_sid` | 2005, 2001, 1990s | 48 GB | 50 cm |

So "the newest year and the one before" means 2025 against 2023, about two years apart.

Where the photos are:

- **S3 archive (complete):** `s3://earthgrep-data-094028239533-usw2/massgis/raw/<set>/`, Infrequent Access. All sets
  finished 28 Nov 11:27 PM ET; `massgis/raw/DONE` lists files and bytes per set. IA reads cost about $0.01 per GB
  retrieved (rough). Read and copy freely; never delete.
- **Search box NVMe (filling):** `/mnt/index/massgis/raw/<set>/`, copied by `to-nvme.sh` (unit on the search box). At
  1:02 AM ET on 29 Nov the 2025 set was on the NVMe and being indexed; 2023, 2021, 2019, 2013 and 2005 were still
  "missing". Check progress with `EG_BOX=eg-search infra/aws/ops/run.sh status to-nvme` or the `massgis` field in the
  search box `/health`.
- **MassGIS web tiles (always there, no login):** Web Mercator XYZ up to z23,
  `https://tiles.arcgis.com/tiles/hGdibHYSPO59RG1h/arcgis/rest/services/<name>/MapServer/tile/{z}/{y}/{x}` with names
  such as `Massachusetts_Aerial_Imagery_2025`, `orthos2023`, `orthos2021`, `USGS_Orthos_2019`. These are recompressed
  and lower quality than the JP2 originals.
- **Original source:** MassGIS's public bucket `download.massgis.digital.mass.gov` (us-east-1, no login). Boxes in our
  VPC cannot server-side copy from it ("VPC endpoints do not support cross-region requests"); copy through the box.

**Other MassGIS layers** (public services checked 26 Nov, not copied to us yet): `MassGIS_Structures` (building
outlines), `MassGIS_Level3_Parcels`, and the tax parcels with assessor fields at
`https://services1.arcgis.com/hGdibHYSPO59RG1h/arcgis/rest/services/Massachusetts_Property_Tax_Parcels/FeatureServer/0/query`.
MassGIS also publishes the statewide parcel and assessor tables and building outlines as downloads. A `massgis`
database on the data box was planned (main Postgres 5432, not the OSM server on 5433, whose volume is swapped every
month) and not built. Whether MassGIS has other useful layers (LiDAR, permits) is not checked.

**Scope for tonight:** the town of Barnstable (the largest town on Cape Cod; villages include Hyannis, Centerville,
Osterville, Cotuit) or all of Cape Cod, which is Barnstable County, 15 towns.

## 5. Setup steps: do these first

### Step 1: AWS login

The CLI profile is `earthgrep-mgmt` (Identity Center with Google sign-in, role `AccountFullAccessRole`). Log in with
the AWS CLI's `aws login` (needs aws-cli 2.32 or newer):

```bash
aws login --profile earthgrep-mgmt
```

Run it on its own: in a pasted block it swallows the lines after it. It opens a browser page. Linus finishes the
Google sign-in there once, at the start of the night. Then check:

```bash
aws sts get-caller-identity --profile earthgrep-mgmt --cli-connect-timeout 2
```

The account must be `094028239533`. Linus's Mac network black-holes IPv6 to AWS, so a call without
`--cli-connect-timeout 2` can hang for a long time; the repo scripts add the flag themselves. Use
`AWS_PROFILE=earthgrep-mgmt` and `AWS_REGION=us-west-2` in every shell you start.

**The login expires.** The repo docs say it lasts up to about 12 hours; presigned URLs die with the session that
signed them. Find out the real expiry (for example `aws configure export-credentials --profile earthgrep-mgmt` and
read the expiration; do not print the keys) and plan for it. When it runs out, run `aws login --profile earthgrep-mgmt`
again yourself. The browser may still hold Linus's Google session, so the page may need only a click; if you have a
browser tool, use it. Find a way that does not need Linus, test it early (well before the session runs out), and write
in the morning report what worked. Do not create IAM users or long-lived access keys for this.

**Keep the Mac awake.** Start `caffeinate -dimsu &` (or with `-t <seconds>`) so the Mac does not sleep. Even so, the
rule from `infra/aws/README.md` stands: any job longer than a few minutes runs on AWS with an instance role (the data
box through `infra/aws/ops/run.sh`, or a box you start), so a Mac sleep or an expired login cannot kill it.

### Step 2: the Anthropic API key

The team key is `earthgrep/shared/ANTHROPIC_API_KEY` in Secrets Manager (a second key is
`earthgrep/shared/ANTHROPIC_API_KEY_FALLBACK`). Load it without printing it, for example into a mode-600 file outside
the repo, and source that file only in the commands that need it:

```bash
umask 077; mkdir -p ~/.earthgrep
aws secretsmanager get-secret-value --profile earthgrep-mgmt --region us-west-2 --cli-connect-timeout 2 \
  --secret-id earthgrep/shared/ANTHROPIC_API_KEY --query SecretString --output text \
  | sed 's/^/ANTHROPIC_API_KEY=/' > ~/.earthgrep/anthropic.env
```

Then prove it works with one tiny Messages API call that prints only the HTTP status and the model name. Two cautions:

- Do not export the key in the shell profile or in the shell that runs Claude Code. Claude Code itself reads
  `ANTHROPIC_API_KEY`, and the session would start billing the team key.
- `.env` files in the repo are git-ignored, but never `git add -f` one, and never paste a key into a test fixture.

Dev and the app already have the key on the App VMs. You need it locally only for experiments and evals.

### Step 3: check the live state

1. `git fetch origin && git log --oneline -5 origin/main`. Check `git remote -v`: the repo is
   `lHabetha/AC215_WorksOnMyMachine` (the old name `lHabetha/WorksOnMyMachine` redirects to it). Linus's checkout may have local changes, so work in your own git worktree from
   `origin/main` and leave his working tree alone.
2. `bash infra/aws/app/deploy.sh status`: dev should run the newest `main` (0c549d5 or later).
3. `bash infra/aws/search/deploy.sh status`: which commit the search box runs. **Possible pending deploy:** PR #376
   (0c549d5, "MassGIS on the NVMe: index survives an unwritable folder, serves tiles while indexing") was merged but,
   when this file was written, its search box deploy was still waiting for a paste by Linus. If the search box runs an
   older commit and its `/health` shows MassGIS sets stuck in "indexing", deploy it with
   `bash infra/aws/search/deploy.sh` (it deploys `origin/main`). The search box serves app.earthgrep.com too: check
   `status` before and after, and run `bash infra/aws/app/search-health.sh` afterwards to see that normal searches
   still answer.
4. `EG_BOX=eg-search infra/aws/ops/run.sh status to-nvme`: how far the MassGIS NVMe copy is.

## 6. How to work

- **Python workspace** (`src/`, Python 3.14, uv): `make sync`, `make check`, `make test`, `make ci-local`,
  `make ci-frontend`. `uv run pytest src/<component>` for one component. ruff with `ANN` (every function annotated),
  ty for types. Config through `earthgrep.config.Settings` (`EARTHGREP_*` env). Validate LLM replies against pydantic
  models. Mark tests that touch the internet `@pytest.mark.network`.
- **Frontend** `src/frontend`: Vite, React, TypeScript, MapLibre. The current app is in `src/frontend/src/app2/`
  (`Shell.tsx`, `ChatPane.tsx`, `MapPane.tsx`, `AgentPicker.tsx`, ...). It is built into the `api` image.
- **Laptop stack:** `make up` (fake agent, :9000, password "dev"). Real Claude calls run on dev.
- **GitHub Actions minutes are gone until 1 Dec**, and few after: your local `make ci-local` is the check. Drafts run
  no CI. Push when a piece is done, not every commit.
- **Database migrations** live in `src/common/earthgrep/migrations/` (numbered SQL files; the newest is `0015_chat_agent.sql`). Take the next
  free number on `main` at merge time.
- **Search box changes** (`src/search`) need `bash infra/aws/search/deploy.sh` after the merge.
- **Long or heavy jobs** (tiling, precomputing over thousands of parcels, model training): run them on AWS, not on the
  Mac. `infra/aws/ops/run.sh <script>` runs a script on the data box as a systemd unit; or start your own box with an
  instance role. The search box has the MassGIS NVMe copy but also serves app.earthgrep.com: do not put heavy load on
  it.
- **Write a decision entry** (next free D number in `docs/decisions.md`) for the main design choices, with the numbers
  that decided them.

## 7. Testing on dev yourself

Make your own dev account. Sign up on https://dev.earthgrep.com with an address like `ma-night-probe@earthgrep.local`
and a password you store in a mode-600 file outside the repo. That address gets no mail, so mark it confirmed with
`bash infra/aws/app/confirm-email.sh dev ma-night-probe@earthgrep.local` (needs the AWS login). For API tests:
Cloudflare answers 403 to Python's default user agent, so send a browser `User-Agent`. Playwright with Chromium is a
good way to click through the UI and take screenshots that you then look at yourself, at desktop and phone width.
Accounts ending in `-probe@earthgrep.local` are left out when users are copied to app.

## 8. Money and compute

- AWS credits: about $10k, valid to Oct 2028. Normal running cost is about $1,900 a month (rough); November is about
  $3,000 because of the recluster. The budget `earthgrep-monthly-3000` only sends alerts and stops nothing, so you are
  the brake.
- Temporary compute is fine for a day or two (a bigger VM, a GPU box). Check Service Quotas before you plan on a GPU
  type; some quotas may be 0. Tag what you start (`Owner=ma-night`, plus when it should stop), stop or terminate your
  own boxes when done, and list every box you started, with its cost so far, in the morning report. Never terminate
  a box you did not start.
- Anthropic: the team key pays for dev and for your experiments. Linus set no number. Log the cost of every
  experiment and keep a running total. If the night looks like it will pass about $100 in total (AWS plus Anthropic,
  rough), write in the log why it is worth it before you go on.

## 9. Things that bit us before

- `aws login` sessions expire and the Mac sleeps: a long copy died that way on 27 Oct. Long jobs go to AWS.
- Overwriting an S3 key destroys the old object. Write new keys.
- `source`-ing an env file with spaces in values broke a search box switch (27 Nov). Read env files as text.
- Scripts that `grep '^EARTHGREP_[A-Z_]+='` dropped variables with digits in their names. Use `[A-Z0-9_]`.
- The search image runs as uid 10001: folders it must write need that owner.
- The parcel service is slow. Do not make a user wait on it for every page view if you can avoid it.
- Haiku vision limits per key: about 4,000 requests per minute; 16 in flight gave no 429s. Image checks were limited
  by chip encoding on the small App VMs (JPEG is about 90 times faster than PNG to encode).
