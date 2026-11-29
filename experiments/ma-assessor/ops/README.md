# Scripts to run the pipeline

They start a batch server, make close-up sheets, and build and publish releases. They need bash, the AWS CLI and
`uv` (on Windows: WSL). Read [the handover](../../../docs/handover/ma-assessor-nic.md) first.

**Safety:** every script checks the AWS account. Your S3 files go to `research/ma-<your name>/`, and `publish.sh` copies a
finished release to `massgis/assessor/`. Both build and publish refuse a name that exists. No script deletes anything in S3.

## Set up (once)

```bash
cd experiments/ma-assessor
export MA_OWNER=nic AWS_PROFILE=earthgrep MA_HOME=~/earthgrep-work/ma-data   # your name, AWS profile and work folder
export MA_PY=$MA_HOME/env/bin/python
export BOX_SUBNET=subnet-08ed001dac3018af6 BOX_SG=sg-0f2113012e2b03017 BOX_AMI=ami-0fcb94efd00764cf7
mkdir -p $MA_HOME && uv venv --python 3.12 $MA_HOME/env && uv pip install --python $MA_HOME/env/bin/python -r requirements.txt

# All checks, pointers, calibrations and label files (about 5 MB, no photos). Take the newest one:
aws s3 ls s3://earthgrep-data-094028239533-usw2/research/ma-night/final-v1/ | grep work-
aws s3 cp s3://earthgrep-data-094028239533-usw2/research/ma-night/final-v1/<newest work-...tar.gz> - | tar -xz -C $MA_HOME
```

Unpack it only into an empty work folder. Otherwise it replaces your own files.

## The scripts

| Script | What it does |
|---|---|
| `box.sh start / wait / status / stop` | your batch server (c6id.16xlarge, about $3.23 an hour, stops itself after 12 hours). `stop` asks first, and only stops a server with your tag. `DRY_RUN=1 ops/box.sh start` only tests your rights |
| `box_restore.sh` | puts everything a build needs on a new server. Runs in the background. It is done when `/nvme/RESTORED` exists: `echo 'ls /nvme/RESTORED; tail -3 /nvme/restore.log' \| ops/ssm.sh -` |
| `ssm.sh` | runs a script on your server. Start long jobs detached, on their own line: `setsid nohup ... > log 2>&1 < /dev/null &` |
| `push.sh` | sends your pipeline code to the server |
| `sheets.sh` | makes close-up sheets, and one task file per agent. It refuses ids that an earlier set used (`check_ids.py`) |
| [`CHECK.md`](CHECK.md) | the rules for the agents that check the close-ups |
| `mix_select.py` | picks which model-mix pointers get a check |
| `release.sh` | validates the checks, calibrates on DEV, builds the release on the server and scores it on DEV |
| `publish.sh` | makes a built release available to the app (a new folder, never over an old one) |

## Add close-up checks and make a release

1. `ops/box.sh start`, `ops/box.sh wait`, `ops/box_restore.sh`, then wait for `/nvme/RESTORED`.
2. Make candidates: one JSON line each, with a **new id prefix for every set** (`id`, `parcel_id`, `view`, `kind`, `box` in 0 to
   1000 of the view, `first`). `candidates.py`, `outline_pointers.py` and `fused_pointers.py` write this format.
3. `ops/sheets.sh n1 my_candidates.jsonl` writes the tasks to `$MA_HOME/chk/shards/n1.00.md` and so on. Use a set name
   that is not taken: `p1` to `p11` are in the snapshot of 29 Nov, 1:25 PM, so `p12` is free. Check with Linus.
4. Give each task file to one Claude **Opus** agent ("Read this file and carry out the task in it exactly"). Agents must not see
   labels, scores or each other's answers. One task is about 108 checks, 10 to 20 minutes and 200,000 to 300,000 tokens.
   A stopped task can go on: it keeps its finished rows.
5. `ops/release.sh ma-20261201nic1 p1,p2,p3,p4,p5,p6,p7,p9,p10,p11,n1` (every set you want, **never `p8`**). It stops if any row
   is missing or broken. Compare its DEV numbers with the last release. DEV changes only if a new set has DEV properties.
6. `ops/publish.sh ma-20261201nic1`. Then change `EARTHGREP_ASSESSOR_S3` in `infra/aws/app/dev.env` in a PR. To go back, point
   it to the old release: old releases stay in S3.
7. `ops/box.sh stop`. Copy anything you need from its disk to S3 first, under a new name.

## What has been tested (29 Nov 2026)

These scripts are cleaned-up versions of the ones that built the releases. Tested in this form, from an empty work folder:

- **Work:** `box.sh` (dry run, start, wait, status, and both refusals: a server already runs, and a server with someone
  else's tag), `ssm.sh` (also with a failing script), `push.sh`, a detached start, and the snapshot with
  `requirements.txt`: it gives exactly the checks and calibration of release `ma-20261129g`.
- **Full restore:** `box_restore.sh` worked on an empty server in about half an hour: 1,272 and 634 rasters, 269 packs and
  163,622 photo entries, with no failed download. After that run started, two lines changed: the download region is now set, and
  the job starts on its own line. The new way to start jobs was tested, but not the whole script again.
- **Not yet run in this form:** `sheets.sh`, `release.sh`, `publish.sh` and the final step of `box.sh stop`. Check their
  output carefully the first time. `release.sh` only publishes when you set `PUBLISH=1`.
