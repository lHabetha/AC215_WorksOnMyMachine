# Your Earthgrep research VM (Anthony)

> **Deleted 2 Dec 2026** to cut the AWS bill: the VM `i-08442e83318bf1cc1` no longer exists. The login, role,
> `research/` prefix and secrets stay. To get a VM again, set `KEEP_VM = True` in `infra/aws/research.py` and run a
> targeted `pulumi up`; the new VM gets a new id, so the id below is out of date.

One VM in the Earthgrep AWS account, Oregon (`us-west-2`): **`eg-research-anthony`**, r7i.2xlarge (8 vCPU, 64 GB RAM),
300 GB disk, Ubuntu 24.04. It has no open ports and no SSH key: you connect through AWS Session Manager. It reads the
whole data bucket and may write `s3://earthgrep-data-094028239533-usw2/research/`. **It stops itself after 12 hours
without work** (no CPU load and no network traffic; an open VS Code window alone does not count). The disk survives
every stop, so nothing is lost; you only pay for the disk (~$30/month) while it is stopped, ~$0.53/hour while running.

Your login can use almost every AWS service in the account (PowerUserAccess); it cannot manage logins or billing.
The live app runs in the same account, so the core infrastructure is read-only for you: the network (VPC, subnet,
security groups), the VMs `eg-app-1/2`, `eg-search`, `eg-data`, the `index/` data and the ops/Pulumi buckets. Your VM
should be all you need; if you do start another, the rules are in [`AGENTS.md`](AGENTS.md).

**For your coding agent:** [`AGENTS.md`](AGENTS.md) has everything about the data (bucket layout, file format, how to
read a region and join years), how it gets onto the disk at boot (`eg-fetch`), boot times and the rules. On the VM
it is `~/AGENTS.md` and `~/CLAUDE.md`.

## 1. Sign in (once)

1. Open https://ssoins-7223a09e27b627a8.us-east-1.portal.amazonaws.com in a fresh private window (bookmark it).
2. Click **Continue with Google** and pick your Harvard account **acs@g.harvard.edu**. Don't type the email: the
   password path does not work for this login.
3. The portal shows "0 accounts, 1 application": that is expected. Click the application **AWS account access** →
   account **Earthgrep Management Account** (094028239533) → role **eg-research-user**; it opens the AWS console.

If the browser keeps offering an old email or shows "Something went wrong", clear its AWS sign-in data once: in
Chrome open `chrome://settings/content/all`, search `aws`, delete the entries (signin.aws, awsapps.com, app.aws,
amazonaws.com, aws.amazon.com), then open the portal again.

## 2. Set up your Mac terminal (once)

Open **Terminal** and paste these one block at a time.

**a) Install the tools.** You need [Homebrew](https://brew.sh) first. If `brew --version` fails, install it with the
one-liner on brew.sh. Then:

```bash
brew install awscli
brew install --cask session-manager-plugin
aws --version                 # must say aws-cli/2.32 or newer (needed for `aws login`)
session-manager-plugin        # prints "...installed successfully"
```

**b) Log the terminal in.** In your browser, sign in to the portal first as in step 1, so that the right account is
already open there.

```bash
aws login --profile earthgrep
```

Your browser opens. Choose **Continue with Google** (acs@g.harvard.edu) and, if asked, the role
**eg-research-user**. When the page says you can close it, go back to Terminal. If it asks for a region, type
`us-west-2`. Then:

```bash
aws configure set region us-west-2 --profile earthgrep
aws sts get-caller-identity --profile earthgrep
```

The last line must show `...assumed-role/eg-research-user/...`. If it shows an error, run `aws login --profile
earthgrep` again. The login lasts up to 12 hours, so you run it again when a command says the session expired.

**c) Make it the default for this terminal window**, so you can drop `--profile`:

```bash
echo 'export AWS_PROFILE=earthgrep' >> ~/.zshrc && source ~/.zshrc
```

**d) Optional shortcuts.** Add these to `~/.zshrc` (`open -e ~/.zshrc`) and open a new terminal tab; then
`eg-start`, `eg-shell` and `eg-stop` do all of step 3:

```bash
EG_VM=i-08442e83318bf1cc1   # eg-research-anthony
eg-start() { aws ec2 start-instances --instance-ids $EG_VM >/dev/null && aws ec2 wait instance-running --instance-ids $EG_VM && echo running; }
eg-shell() { aws ssm start-session --target $EG_VM; }
eg-stop()  { aws ec2 stop-instances --instance-ids $EG_VM >/dev/null && echo stopping; }
```

## 3. Get into the VM

Your VM is **`i-08442e83318bf1cc1`**.

```bash
aws ec2 start-instances --instance-ids i-08442e83318bf1cc1      # if it is stopped; ~1 minute until you can connect
aws ec2 wait instance-running --instance-ids i-08442e83318bf1cc1  # returns once it runs; give it ~1 more minute
aws ssm start-session --target i-08442e83318bf1cc1             # opens a shell on the VM
```

On the VM you start as `ssm-user`; switch to your own user and look around:

```bash
sudo su - ubuntu
cat ~/EARTHGREP.txt          # short summary of the machine
ls /data/index               # the data eg-fetch copied at boot (NL + US-MA, ~2½ minutes after start)
```

`exit` twice leaves the VM. Stop it when you're done (or let the 12 h auto-stop do it; the disk is kept):

```bash
aws ec2 stop-instances --instance-ids i-08442e83318bf1cc1
```

If something fails:

| Message | Fix |
|---|---|
| `SessionManagerPlugin is not found` | step 2a, `brew install --cask session-manager-plugin` |
| `ExpiredToken` / `session expired` / `Unable to locate credentials` | `aws login --profile earthgrep` |
| `TargetNotConnected` | the VM is stopped or still booting: start it, wait a minute |
| `AccessDenied` on `eg-app-*`, `eg-search`, `eg-data` | expected: the core VMs are off limits; use your own |
| `AccessDenied` on your own VM | wrong role or account; `aws sts get-caller-identity` must show `eg-research-user` |

### VS Code (Remote - SSH over Session Manager)

Make a key once (`ssh-keygen -t ed25519 -f ~/.ssh/earthgrep`, press Enter at the prompts) and add this to
`~/.ssh/config` (create the file if it doesn't exist, e.g. `open -e ~/.ssh/config` after `touch ~/.ssh/config`):

```
Host eg-research
  HostName i-08442e83318bf1cc1
  User ubuntu
  IdentityFile ~/.ssh/earthgrep
  ProxyCommand sh -c "aws ec2-instance-connect send-ssh-public-key --profile earthgrep --region us-west-2 --instance-id %h --instance-os-user ubuntu --ssh-public-key file://$HOME/.ssh/earthgrep.pub >/dev/null && aws ssm start-session --profile earthgrep --region us-west-2 --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p"
```

The ProxyCommand pushes your public key to the VM for 60 seconds (EC2 Instance Connect) and tunnels SSH through
Session Manager, so no key is stored on the VM and no port is open. Test with `ssh eg-research`, then in VS Code:
**Remote-SSH: Connect to Host… → eg-research**. Start the VM first; an `aws login` that ran out shows as
"Connection closed".

## 4. Data

On the VM, `EARTHGREP_DATA_BUCKET` is set and the AWS CLI, git, tmux, build tools and `uv` are installed. At every
boot `eg-fetch` copies the regions in `~/earthgrep-regions.txt` (default Netherlands and Massachusetts, all 9 years at
40 m) to `/data/index/`; details in [`AGENTS.md`](AGENTS.md).

| Where | What |
|---|---|
| `s3://earthgrep-data-094028239533-usw2/index/l40-<year>/<build_id>/` | the 40 m cluster index per year (2017–2025), as the app uses it |
| `s3://earthgrep-data-094028239533-usw2/index/l320-<year>/<build_id>/` | the 320 m layer per year |
| `s3://earthgrep-data-094028239533-usw2/research/` | yours to write (results, intermediate layers) |
| `https://data.source.coop/tge-labs/aef/v1/annual/` | the raw AlphaEarth COGs (public HTTPS, range reads, no login) |

For raw 40 m vectors without clusters, read the COGs' overview level 2 directly (`earthgrep.aef.read_level` in
`src/common`; see `CLAUDE.md` for de-quantisation and the `-128` mask). Good starter regions, all with 2017–2025:

| Region | 40 m cells per year | All 9 years |
|---|---|---|
| Netherlands (`NL`) | 26.0 M | fits in RAM (64 B/cell × 26 M × 9 ≈ 15 GB as int8) |
| Massachusetts (`US-MA`) | 13.3 M | fits in RAM; the golf-course tests used it |
| Germany (16 × `DE-xx`) | 223 M | 145 GB on disk, one year at a time in RAM |

Every year has the same cells (join years by cell id) but its own clusters. Attribution wherever you show the data: "The AlphaEarth Foundations Satellite Embedding dataset
is produced by Google and Google DeepMind."

### OpenStreetMap (OSM)

Your VM can read the shared OSM database: all 43 countries (built 28 Oct 2026 from Geofabrik, rebuilt every month),
PostGIS on `eg-data` (10.40.1.11), port 5433, database `osm`, read-only user `osm_reader`. The VM's role may read its
password; your own login cannot (that is intended), so run this on the VM:

```bash
PW=$(aws secretsmanager get-secret-value --region us-west-2 --secret-id earthgrep/shared/OSM_READER_PASSWORD \
  --query SecretString --output text)
psql "postgresql://osm_reader:$PW@10.40.1.11:5433/osm" -c "SELECT count(*) FROM regions"   # 590
```

Tables (all tags as `jsonb`, WGS84): `osm_polygons` (440 M), `osm_lines` (223 M), `osm_points` (214 M), and `regions`
(the index's 590 regions with ids like `US-MA`, `DE-BY`). Queries are limited to 60 s; filter by tag and region, e.g.
golf courses in Bavaria take ~3 s. Details and example SQL in [`AGENTS.md`](AGENTS.md). Credit "© OpenStreetMap
contributors" wherever you show OSM data.

## 5. Good to know

- **Bigger VM:** in the console (EC2, Oregon) *Instance state → Stop*, then *Actions → Instance settings → Change
  instance type* → `r7i.4xlarge` (128 GB, ~$1.06/hour), start it. Pulumi leaves your choice alone.
- **Long jobs:** run them in `tmux` so they survive a closed laptop. A job that computes or downloads keeps the VM
  awake; a job that waits silently for more than 12 hours does not.
- **More disk:** ask in the project; the root disk can grow without losing data.
- Infra code: `infra/aws/research.py` (VM, role, login) and `infra/aws/research/` (boot script, auto-stop).
