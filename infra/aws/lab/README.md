# Your Earthgrep agent lab (Luka)

Your own copy of the Earthgrep app, for tuning search agent v2 (harness, prompts) and benchmarking it:

- **https://luka.earthgrep.com**: the app (the `/app2` UI, same as dev.earthgrep.com) running **whatever branch you
  deploy**. Login: the app's own accounts. Signup is closed; you are the admin and can invite people.
- **VM `eg-lab-luka`**: m7i.large (2 vCPU, 8 GB), 60 GB disk, Ubuntu 24.04, Oregon (`us-west-2`), private IP
  10.40.1.41. No SSH key and no open port to the internet: you connect through AWS Session Manager.
- **What is real and what is yours.** The search (the search box, all 43 countries, 2017–2025) and the OSM database
  are the real, shared ones, read-only. The Postgres and Redis behind your app run on your VM, so accounts, chats,
  job queue, cost ledger (`llm_calls`) and traces are yours alone; real users' data on app/dev is not reachable. The
  agent uses **your own Anthropic key**, which you set on the VM yourself (§3, `sudo eg-set-key`); everything else
  (VM, search, imagery) runs on the team's AWS credits.
- **Satellite imagery** is the same code as dev: the image router (NAIP, national orthophotos, Esri World Imagery,
  Sentinel-2), the NAIP footprint index (synced at every deploy) and the orthophoto keys. It is whatever your branch
  contains, so keep your branch up to date with `main`; a deploy says so when your branch lacks commits of main.
- Your worker runs **2 agent jobs at a time** (`infra/aws/lab/lab.env`), because the search box is shared with the
  live app. Please don't raise that without asking Linus.

Code: [`infra/aws/lab.py`](../lab.py) (Pulumi), [`vm/`](vm/) (on the VM), [`deploy.sh`](deploy.sh) (your laptop),
[`infra/compose/aws-lab.yml`](../../compose/aws-lab.yml). Rough cost: ~$80/month for the VM, plus your API spend.

## 1. Sign in to AWS (once)

Exactly as in [`../research/README.md`](../research/README.md) §1 and §2 (Anthony's guide), with two differences:
use **your** Google account, and the role is **`eg-lab-luka-user`**. At the end,
`aws sts get-caller-identity --profile earthgrep` must show `...assumed-role/eg-lab-luka-user/...`.

What your login may do: almost every AWS service (PowerUserAccess), minus the core infrastructure (network, the VMs
`eg-app-1/2`, `eg-search`, `eg-data`, Anthony's VM, the index data, ops/Pulumi buckets, production secrets). Your own
VM is excepted: you can open a shell on it, stop, start and resize it.

## 2. Deploy a branch

Push your branch to GitHub (repo `lHabetha/AC215_WorksOnMyMachine`), then from your clone of the repo:

```bash
infra/aws/lab/deploy.sh my-branch        # luka.earthgrep.com <- origin/my-branch (build + restart, ~2-5 min)
infra/aws/lab/deploy.sh main             # back to main; a tag or commit sha works too
infra/aws/lab/deploy.sh status           # what runs + /health
infra/aws/lab/deploy.sh logs             # last 200 lines of the agent worker (or: logs api)
```

Build and restart drain running agent jobs first (up to 5 min). Settings that are not secrets come from your branch:
`infra/aws/app/dev.env` (dev's agent flags) and then `infra/aws/lab/lab.env` on top, so to try a flag, change
`lab.env` in your branch and deploy it. Prompts live in `src/agents/earthgrep_agents/v2/prompts/`; the harness in
`src/agents/earthgrep_agents/v2/` (guide: `docs/agent/README.md`).

**Database.** Your Postgres keeps its data across deploys. If a branch changes the schema (`migrations/`) and you go
back, reset it in a shell on the VM: `cd /opt/earthgrep/lab/repo && sudo docker compose down -v && sudo eg-deploy main`
(deletes your accounts too; make the admin again as in §4).

## 3. A shell on the VM

```bash
id=$(aws ec2 describe-instances --filters Name=tag:Name,Values=eg-lab-luka --query 'Reservations[].Instances[].InstanceId' --output text)
aws ssm start-session --target "$id"
sudo eg-set-key                                              # once: your Anthropic API key (hidden; never leaves the VM)
sudo eg-deploy my-branch                                     # the same deploy, from the VM
cd /opt/earthgrep/lab/repo && sudo docker compose logs -f agents
sudo docker compose exec postgres psql -U earthgrep          # your database (jobs, messages, llm_calls, query_runs)
```

Agent traces (one gzipped JSONL per job) are in `/opt/earthgrep/data/traces/`. `uv` is installed for user `ubuntu`
(`sudo -iu ubuntu`). You may write `s3://earthgrep-data-094028239533-usw2/lab/luka/` (keep benchmark runs there).
The VM runs all the time (no idle stop), so the site is always up; stop it with `aws ec2 stop-instances` if you are
away for weeks and start it again later (the deployed branch comes back at boot).

## 4. First login (once)

Linus sets a one-time lab password (§5). On https://luka.earthgrep.com the app asks for it and then for your email
and password: that makes you the admin. Then you can invite others from the app.

## 4b. Benchmark

[`scripts/bench.py`](../../scripts/bench.py) runs a prompt set against your site, judged by the v2 rules
(`src/agents/earthgrep_agents/v2/evals/rules.py`), and keeps every run in its own directory,
`bench-runs/<Boston time>-<build>[-label]` with `run.json` and `results.jsonl` (pass/fail, time, cost, tools, final
text and all job events per prompt). Two prompt sets: `live_prompts` (the 15 CP3 prompts: follow-ups, routing, files)
and `bench_queries` (D37: 20 new searches plus 3 `all_*` recall queries that ask for every match, so up to 500
results, scored for **precision of the shown places and recall against frozen OSM truth**; `--core` is the cheap subset of 8, and `--only golf_ma solar_tx airports_co quarry_vt nuclear_fr
military_nv military_fr_ges prison_tx` is the SEED set of the seed-finding work, D38). A third set, `bench_anthony`,
is Anthony's six year and change queries over New England; it has no truth and is judged on years, direction and regions. The agent is not deterministic,
so repeat prompts and compare runs; every run and its decision goes in `docs/agent/experiment-log.md`.

Once, on the VM (as `ubuntu`; the root checkout at `/opt/earthgrep/lab/repo` is not writable for you and its `.env`
is root-only, so work in your own clone):

```bash
git config --global --add safe.directory /opt/earthgrep/lab/repo      # the root checkout is the clone's origin
git clone /opt/earthgrep/lab/repo ~/repo && cd ~/repo
git fetch origin +refs/remotes/origin/<your branch>:refs/heads/<your branch> && git checkout <your branch>
uv sync --all-packages --group bench                       # uv downloads Python 3.14; bench = wandb
uv run wandb login                                         # once; the key lands in ~/.netrc
```

The root checkout only fetches GitHub on a deploy; to see a newer push without one, `sudo git -C /opt/earthgrep/lab/repo
fetch origin`, then `git fetch origin refs/remotes/origin/<your branch> && git reset --hard FETCH_HEAD` in your clone.
Each session (or in `tmux`, so a run survives a closed laptop):

```bash
cd ~/repo && . infra/aws/lab/bench-env.sh                  # EG_* hosts and EARTHGREP_OSM_DSN (secret, never printed)
uv run python scripts/bench.py truth                       # builds scripts/truth/ from PostGIS ($0); commit it
EG_PASSWORD=... uv run python -u scripts/bench.py run https://luka.earthgrep.com --email you@example.com \
    --prompts bench_queries --core --repeat 2 --max-usd 4 --label my-change --wandb --wandb-entity <team>
EG_PASSWORD=... uv run python -u scripts/bench.py run https://luka.earthgrep.com --email you@example.com \
    --wandb --resume bench-runs/<dead run>                 # continue it: finished rows skipped, W&B run resumed
uv run python scripts/bench.py compare bench-runs/<run A> bench-runs/<run B>   # pass, s, $, precision, recall
uv run python scripts/bench.py spend                       # every run's cost against the $75 budget
aws s3 sync bench-runs/ s3://earthgrep-data-094028239533-usw2/lab/luka/bench/   # keep runs
```

Always target the https address, even from the VM: the session cookie is secure-only, so `http://127.0.0.1:9000`
logs in and then gets 401 on every job. A core run (8 queries × 2) is about $2.5 and 20 min; the full set with 3 repeats about $10–12 and an hour, with your
worker at 2 jobs at a time. Truth and the search box are reachable only from the VM; `run` itself works from a laptop.

## 5. Setup (Linus, once)

1. `infra/aws/lab.py`: Luka's Google email into `LABS`; PR merged.
2. Targeted `pulumi up` (paste command from the lab thread), which creates the VM, its role, the `eg-lab` security
   group, the `eg-lab-luka-user` login and the secrets `earthgrep/lab-luka/*`.
3. Nothing for the Anthropic key: Luka sets his own on the VM (`sudo eg-set-key`, §3).
4. Lab password: `infra/aws/app/set-password.sh lab-luka`, then `EG_LAB=luka infra/aws/lab/deploy.sh main`.
5. Cloudflare: dash.cloudflare.com → **Networking → Tunnels** → **earthgrep-app** → tab **Routes** → **+ Add route**
   → **Published application** → Subdomain `luka`, Domain `earthgrep.com`, Service URL `http://10.40.1.41:9000` →
   Save. (The App VMs' connectors forward it to the lab VM; the lab has no tunnel of its own.)
6. Check: `curl -4 https://luka.earthgrep.com/health`.
