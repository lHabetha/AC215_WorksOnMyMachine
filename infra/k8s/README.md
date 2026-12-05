# Earthgrep on Kubernetes (k3s over the two App VMs)

MS5 asks for the app on a Kubernetes cluster, with scaling shown by hand. This folder holds the manifests. The
scripts that install the cluster and deploy to it live next to the VM scripts in [`infra/aws/app/`](../aws/app/).

**Live:** dev.earthgrep.com runs here since 26 Nov 2026, 2:11 AM ET (no downtime). The rollout and the scaling log
for the MS5 report: [`docs/ms5/kubernetes.md`](../../docs/ms5/kubernetes.md). app.earthgrep.com runs here since 4 Dec
2026 (namespace eg-app, `deploy.sh to-k8s app`).

## What runs where

```
Cloudflare tunnel (cloudflared, host network, one per VM)
   dev.earthgrep.com -> 127.0.0.1:9001 on either VM
           |
   k3s cluster: eg-app-1 (10.40.1.21, server)  +  eg-app-2 (10.40.1.22, agent)
     namespace eg-dev
       Service api (NodePort 9001, loopback only) --> Deployment api     2 copies, one per VM
                                                      Deployment agents  2-4 copies (HPA on CPU)
           |
   outside the cluster, unchanged VMs:
     data box 10.40.1.11  Postgres (earthgrep_dev), Redis (DB 1, job queue earthgrep:jobs), OSM PostGIS
     search box 10.40.1.12:9200
```

- **Pods.** The API image also serves the web app (`src/api/Dockerfile` builds the frontend into it), so the API
  Deployment is the frontend too. The agent workers take jobs from Redis and have no port.
- **State stays outside.** Sessions, chats and accounts are in Postgres; jobs are in Redis. Any API copy can answer any
  request, and any worker can take any job. So both scale freely.
- **Same dev data.** Kubernetes dev uses the dev stack's database, Redis DB, secrets and flags (`/opt/earthgrep/dev/.env`,
  written by `deploy-stack.sh` from Secrets Manager and `infra/aws/app/dev.env`). Accounts and chats carry over.
- **app.earthgrep.com** moves the same way, after a release: `deploy.sh to-k8s app` (namespace eg-app, its own
  database, Redis DB 0, secrets and `app.env`; preview on 9010, then 9000). Both stacks then share the two nodes:
  2 API copies and 2-4 workers each. `deploy.sh k8s-status` shows the memory; the VMs have 8 GB each.
- **Why k3s, not EKS.** EKS costs about $75/month (rough, list price) for the control plane alone and needs a registry
  and a load balancer or ingress on top. k3s runs on the two App VMs we already pay for, at $0 extra. Memory is the
  limit: m7i.large has 8 GB per VM, shared with the app stack. `deploy.sh k8s-status` shows the use.

### Network choices

- kube-proxy runs in iptables mode with `nodeport-addresses=127.0.0.1/32`. A NodePort then exists only as
  `127.0.0.1:<port>` on every node. That is the same place compose put the stack, so the tunnel needs no change.
- The NodePort rule catches loopback traffic before Docker's port forward. So the switch from compose to Kubernetes
  has no gap: Kubernetes takes port 9001 while compose still runs, then compose stops.
- Traefik and the ServiceLB are off: nothing listens on 80/443.
- Between the VMs, the security group `eg-app` admits only `eg-app` on 6443/tcp (API server), 10250/tcp (kubelet,
  metrics-server) and 8472/udp (flannel VXLAN pod network): `infra/aws/network.py`, applied with
  `infra/aws/app/k8s-pulumi.sh`.
- No registry: every VM builds the images (as it does for compose) and imports them into k3s's containerd
  (`imagePullPolicy: Never`). The server waits until every node lists the new images before it applies.

## Files

| File | What |
|---|---|
| `base/api.yaml` | API Deployment (2 copies, spread over the nodes, `/health` probes) and the NodePort Service |
| `base/agents.yaml` | worker Deployment (330 s grace period: workers drain), HPA 2-4 on CPU, PodDisruptionBudgets |
| `overlays/dev/` | namespace `eg-dev`, port 9001 |
| `overlays/app/` | namespace `eg-app`, port 9000 (`to-k8s app`, Dec 2026) |
| [`../aws/app/vm/k3s-install.sh`](../aws/app/vm/k3s-install.sh) | on a VM: install k3s (pinned version), server or agent by IP |
| [`../aws/app/vm/k8s-apply.sh`](../aws/app/vm/k8s-apply.sh) | on the server: wait for images, render overlay + tag + port + Secret, apply, wait |
| [`../aws/app/vm/deploy-stack.sh`](../aws/app/vm/deploy-stack.sh) | builds and imports on every VM when `/opt/earthgrep/<stack>/RUNTIME` is `k8s` |
| [`../aws/app/deploy.sh`](../aws/app/deploy.sh) | laptop commands (below), through SSM |

The settings reach the pods as one Secret, `eg-env-<hash>`, generated from the stack's `.env`. Its name carries a hash
of its content, so a changed flag or a rotated secret rolls the pods on the next deploy or `deploy.sh refresh`.

## Commands (from a laptop, after `aws login --profile earthgrep-mgmt`)

Once, in this order:

```bash
bash infra/aws/app/k8s-pulumi.sh       # firewall rules + join token (done 25 Nov 2026)
infra/aws/app/deploy.sh dev            # puts the new VM scripts on both VMs (dev stays on compose)
infra/aws/app/deploy.sh k8s-install    # k3s server on eg-app-1, agent on eg-app-2; prints the nodes
infra/aws/app/deploy.sh to-k8s dev     # dev.earthgrep.com -> Kubernetes (preview on 9011, then 9001, then compose dev off)
```

Then:

```bash
infra/aws/app/deploy.sh dev [ref]             # deploy a commit: builds on both VMs, rolling update, no downtime
infra/aws/app/deploy.sh k8s-status            # nodes, pods (and on which VM), HPA, CPU and memory
infra/aws/app/deploy.sh k8s-scale api 4       # scale the API by hand (the next deploy resets it to 2)
infra/aws/app/deploy.sh k8s-scale agents 4    # pin the workers to 4 copies
infra/aws/app/deploy.sh k8s-scale agents auto # back to the autoscaler (2-4 on CPU)
infra/aws/app/deploy.sh refresh               # after a secret changed: new Secret, pods roll
infra/aws/app/deploy.sh keycheck              # Anthropic keys of a worker pod (last 4 chars) + API answer
infra/aws/app/deploy.sh to-compose dev        # back to compose (one command); Kubernetes dev is deleted
infra/aws/app/deploy.sh release               # app.earthgrep.com <- the commit dev runs (on Kubernetes once moved)
infra/aws/app/deploy.sh to-k8s app            # once, after a release: app.earthgrep.com -> Kubernetes (preview 9010, then 9000)
infra/aws/app/deploy.sh k8s-scale agents 3 app   # scaling takes the stack as last word (default dev)
```

On a VM (`aws ssm start-session --target <id>`, then `sudo -i`): `k3s kubectl -n eg-dev get pods -o wide`,
`k3s kubectl -n eg-dev logs deploy/api`, `journalctl -u k3s` (server) or `journalctl -u k3s-agent`.

### Scaling for the MS5 report

The rubric asks for scaling up and down by hand, with the commands and logs or screenshots. `k8s-scale` prints the
time (Boston), the HPA, and every pod with its node, before and after; that output is the log. A demo:

```bash
infra/aws/app/deploy.sh k8s-status
infra/aws/app/deploy.sh k8s-scale agents 4    # 2 -> 4 workers, spread over both VMs
infra/aws/app/deploy.sh k8s-scale api 4       # 2 -> 4 API copies
infra/aws/app/deploy.sh k8s-scale api 2
infra/aws/app/deploy.sh k8s-scale agents auto # the HPA takes over again; it scales down after 10 min
```

The HPA uses CPU (70 % of the 100m request). The workers mostly wait on the LLM and the search box, so CPU only rises
when many jobs run tool code at once. Queue length (KEDA on the Redis list) is the better signal later.

## Tested (26 Nov 2026, in a cloud container)

A 2-node k3s v1.37.2+k3s1 cluster: the server on the host next to Docker (as on the VMs) and an agent node in a
container on its own network. Fake data box (postgres:16, redis:7), the real `api` and `agents` images, fake `aws`
(secrets from files, SSM runs the command locally). Everything ran through the real scripts:

- `k3s-install.sh` wrote the server and agent configs; the agent joined the server.
- `deploy-stack.sh dev <sha>` with `EG_RUNTIME=k8s`: built, imported, waited for the image on the second node, applied;
  API and workers came up on both nodes and reached Postgres and Redis across the pod network.
- Port 9001 held by a Docker container on `127.0.0.1:9001` (as compose dev): applying the Service on 9001 moved
  `curl 127.0.0.1:9001/health` to Kubernetes at once, on both nodes. The node's own IP got no answer on 9001.
- One chat message end to end (`scripts/e2e_query.py`): account, login, job through Redis, a worker pod answered.
- `deploy.sh k8s-scale api 4` / `api 2` / `agents 3` / `agents 1` / `agents auto`: each reached the wanted count.
- `deploy.sh to-compose dev` and `to-k8s dev`: round trip.

Two things differ from the VMs and were set only in the test: the container has cgroup v1 (kubelet needs
`fail-cgroupv1=false`) and may not lower `oom_score_adj` (containerd `restrict_oom_score_adj`). The VMs run Ubuntu
24.04 with cgroup v2 and real root, so they need neither.

Found and fixed in the test: the worker health check starts a Python process (about 2 CPU-seconds). As a readiness
probe every 15 s plus liveness every 30 s it cost about 200m CPU per idle worker and pushed the HPA to its maximum.
Now it is a liveness probe once a minute, with no readiness probe (the workers have no Service).

## Later

- **Deploy on merge.** A job on every merge to main that runs `deploy.sh dev <sha>`. Either a GitHub Actions job with an
  AWS role through OIDC (needs a Pulumi role, and GitHub minutes after 1 Dec), or a runner on an AWS box that watches
  main: the ops runner ([`infra/aws/ops/go/README.md`](../aws/ops/go/README.md)) already runs merged `deploy dev`
  steps, so a merge hook there is small. Nothing here needs to change for either.
- **Autoscaling on queue length** (KEDA), and a node autoscaler if we ever add VMs.
