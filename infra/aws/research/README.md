# Your Earthgrep research VM (Anthony)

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

## 2. Set up your Mac's terminal (once)

1. Install the [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) (2.32 or
   newer, for `aws login`) and the
   [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html),
   which `aws ssm start-session` needs. With [Homebrew](https://brew.sh):

   ```bash
   brew install awscli session-manager-plugin
   aws --version                  # aws-cli/2.32 or newer
   session-manager-plugin         # "...installed successfully..." = it is there
   ```

2. In your normal browser, sign in to the console as in step 1 (portal → **AWS account access** → **eg-research-user**).
   `aws login` hands that console session to the terminal. If the browser keeps showing an old sign-in page with
   your email pre-filled, delete its AWS site data first (Chrome: `chrome://settings/content/all`, search `aws`,
   delete `signin.aws`, `awsapps.com`, `app.aws`, `amazonaws.com`).

3. Log the terminal in and set the region:

   ```bash
   aws login --profile earthgrep                     # browser opens: confirm the eg-research-user session
   aws configure set region us-west-2 --profile earthgrep
   aws sts get-caller-identity --profile earthgrep   # ...assumed-role/eg-research-user/... = it works
   ```

4. Optional, so you don't type `--profile` every time: add to `~/.zshrc`

   ```bash
   export AWS_PROFILE=earthgrep
   EG_VM=i-08442e83318bf1cc1   # eg-research-anthony
   eg-start() { aws ec2 start-instances --instance-ids $EG_VM >/dev/null && aws ec2 wait instance-running --instance-ids $EG_VM && echo running; }
   eg-shell() { aws ssm start-session --target $EG_VM; }
   eg-stop()  { aws ec2 stop-instances --instance-ids $EG_VM >/dev/null && echo stopping; }
   ```

   and open a new terminal tab.

Run `aws login --profile earthgrep` again whenever the CLI says the session expired (it lasts up to 12 hours).

## 3. Start, connect, stop (from the terminal)

Your VM is `eg-research-anthony`, instance id **`i-08442e83318bf1cc1`**.

```bash
export AWS_PROFILE=earthgrep
ID=i-08442e83318bf1cc1

aws ec2 describe-instances --instance-ids $ID --query 'Reservations[0].Instances[0].State.Name' --output text
aws ec2 start-instances --instance-ids $ID          # if it says "stopped"
aws ec2 wait instance-running --instance-ids $ID    # returns once it runs; give it ~1 more minute before connecting

aws ssm start-session --target $ID                  # a shell on the VM (as ssm-user)
sudo su - ubuntu                                    # on the VM: become ubuntu (home, uv, ~/AGENTS.md, /data/index)
exit; exit                                          # leave the VM again (the VM keeps running)

aws ec2 stop-instances --instance-ids $ID           # when you're done (or let the 12 h auto-stop do it)
```

Boot times: reachable ~1 minute after start, data for the regions in `~/earthgrep-regions.txt` on `/data/index`
~2½ minutes after start (`cat /data/index/FETCHED` shows when the last copy finished; log in
`/var/log/earthgrep/fetch.log`).

| You see | Means / fix |
|---|---|
| `TargetNotConnected` | VM is stopped or still booting: start it, wait a minute, try again |
| `ExpiredToken`, `...session has expired`, "Connection closed" | run `aws login --profile earthgrep` again |
| `SessionManagerPlugin is not found` | `brew install session-manager-plugin` |
| `AccessDenied` on `eg-app-*`, `eg-search`, `eg-data` | expected: core VMs are off limits; use your own |

### VS Code (Remote - SSH over Session Manager)

Make a key once (`ssh-keygen -t ed25519 -f ~/.ssh/earthgrep`) and add this to `~/.ssh/config`:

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

## 5. Good to know

- **Bigger VM:** in the console (EC2, Oregon) *Instance state → Stop*, then *Actions → Instance settings → Change
  instance type* → `r7i.4xlarge` (128 GB, ~$1.06/hour), start it. Pulumi leaves your choice alone.
- **Long jobs:** run them in `tmux` so they survive a closed laptop. A job that computes or downloads keeps the VM
  awake; a job that waits silently for more than 12 hours does not.
- **More disk:** ask in the project; the root disk can grow without losing data.
- Infra code: `infra/aws/research.py` (VM, role, login) and `infra/aws/research/` (boot script, auto-stop).
