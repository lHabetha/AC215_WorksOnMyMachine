# MS5: the app on Kubernetes, with scaling by hand and an autoscaler

Status, final (14 Dec 2026): both sites run on Kubernetes (k3s over the two App VMs): dev.earthgrep.com since
26 Nov (namespace eg-dev) and app.earthgrep.com since 4 Dec (namespace eg-app). App runs release `v2026.12.14`
(`bfdc49d`), dev the newest `main`. The sections below record the rollout of 26 Nov and 4 Dec. Design, files and the full command list: [`infra/k8s/README.md`](../../infra/k8s/README.md).

All times below are Boston time (EST).

## What runs where

| Part | Where | Copies |
|---|---|---|
| API (also serves the web app) | Kubernetes Deployment `api`, namespace `eg-dev` | 2, one per VM; scaled by hand |
| Agent workers (take chat jobs from Redis) | Kubernetes Deployment `agents` | 2 to 4, HorizontalPodAutoscaler on CPU |
| Postgres, Redis, OSM PostGIS | data box VM | unchanged |
| Search service | search box VM | unchanged |

Nodes: `ip-10-40-1-21` (eg-app-1, k3s server) and `ip-10-40-1-22` (eg-app-2, k3s agent), both k3s v1.37.2+k3s1 on
Ubuntu 24.04. The Cloudflare tunnel still sends dev.earthgrep.com to `127.0.0.1:9001` on either VM; that port is now
a Kubernetes NodePort.

## How it was rolled out

Every step was a merged file in `infra/aws/ops/go/`, run by the ops runner on the data box
([`infra/aws/ops/go/README.md`](../../infra/aws/ops/go/README.md)). Nobody typed a command on a VM.

| Time (26 Nov) | Step | Result |
|---|---|---|
| 2:01 to 2:03 AM | `deploy dev` | new VM scripts on both VMs, dev still on compose |
| 2:05 to 2:06 AM | `k8s-install` | k3s server on eg-app-1, agent on eg-app-2, both nodes Ready |
| 2:08 to 2:11 AM | `to-k8s dev` | preview on port 9011, then 9001 moved to Kubernetes, then compose dev stopped |
| 2:13 AM | `confirm-email dev <test account>` | test account confirmed |
| 2:14 to 2:15 AM | scaling demo (below) | every step reached the wanted count |

Uptime check during the move and the demo: a loop asked `https://dev.earthgrep.com/health` every 3 s from 2:06 to
2:17 AM. 197 of 197 answers were 200.

Real chat through the Kubernetes workers: "solar farms in Rhode Island" (a test account, sent with
`scripts/e2e_query.py`) finished in 62 s with 73 sure solar farms among 100 places checked, for $0.18.

### app.earthgrep.com (4 Dec 2026)

`deploy.sh release` (tag `v2026.12.04` = `ac40540`, the commit dev ran), `copy-users.sh`, then `deploy.sh to-k8s app`
(PR #417): preview on port 9010 beside compose, then 9000 moved to Kubernetes, then compose app stopped. Run from a
laptop on 4 Dec; the app pods started around 9:28 PM ET (`release` pushes a git tag, so it is not an ops-runner step).

Checked afterwards: `deploy k8s-status` (ops step `20261205-01-k8s-status-app`, 10:08 PM ET) shows eg-app with 2 API
copies and 2 workers, one of each per VM, 0 restarts, next to eg-dev (2 API, 4 workers). Both nodes at 41 % and 51 %
memory, lower than with compose app (78 % on eg-app-1 on 26 Nov). A real chat on app.earthgrep.com ("solar farms in
Rhode Island", test account, `scripts/e2e_v2.py --expect results`) finished in 44 s with 64 solar farms, for $0.16.

## Scaling demo (manual up and down, then the autoscaler)

Commands (the same ones work from a laptop with `infra/aws/app/deploy.sh`):

```bash
deploy.sh k8s-status              # 2:13:56 AM  before
deploy.sh k8s-scale agents 4      # 2:14:07 AM  workers 2 -> 4
deploy.sh k8s-scale api 4         # 2:14:16 AM  API 2 -> 4
deploy.sh k8s-status              # 2:14:28 AM  peak
deploy.sh k8s-scale api 2         # 2:14:39 AM  API 4 -> 2
deploy.sh k8s-scale agents 2      # 2:14:48 AM  workers 4 -> 2
deploy.sh k8s-scale agents auto   # 2:14:57 AM  back to the autoscaler (2-4 on CPU)
deploy.sh k8s-status              # 2:15:04 AM  after
```

`k8s-scale agents <n>` pins the autoscaler to n (min = max = n), so it does not undo the manual step. `auto` puts
back min 2, max 4. `k8s-scale api <n>` scales the Deployment; the next deploy resets it to 2.

### Pods per node

| Time | api on node 21 / 22 | agents on node 21 / 22 | Autoscaler (CPU / target, min-max, replicas) |
|---|---|---|---|
| 2:13:56 before | 1 / 1 | 1 / 1 | 541 % / 70 %, 2-4, 2 |
| 2:14:09 agents 4 | 1 / 1 | 2 / 2 | pinned 4-4 |
| 2:14:23 api 4 | 2 / 2 | 2 / 2 | 583 %, 4-4, 4 |
| 2:14:42 api 2 | 1 / 1 | 2 / 2 | 669 %, 4-4, 4 |
| 2:14:51 agents 2 | 1 / 1 | 1 / 1 | pinned 2-2 |
| 2:14:59 auto | 1 / 1 | 2 / 2 | 802 %, 2-4: scaled up to 4 at once |

New pods were Running 3 to 8 seconds after each command. The scheduler spread them over both VMs each time.

### Log excerpts

Scale the workers up (`k8s-scale agents 4`):

```
Thu Nov 26 02:14:07 EST 2026
horizontalpodautoscaler.autoscaling/agents patched
ready/current/wanted: 4/4/4
Thu Nov 26 02:14:09 EST 2026
NAME                      READY   STATUS    RESTARTS   AGE     IP          NODE
agents-6cd7448b94-66hhz   1/1     Running   0          4m18s   10.42.1.2   ip-10-40-1-22
agents-6cd7448b94-74sbq   1/1     Running   0          3s      10.42.0.8   ip-10-40-1-21
agents-6cd7448b94-nhln9   1/1     Running   0          4m18s   10.42.0.6   ip-10-40-1-21
agents-6cd7448b94-vpt8j   1/1     Running   0          3s      10.42.1.4   ip-10-40-1-22
```

Scale the API up (`k8s-scale api 4`):

```
Thu Nov 26 02:14:16 EST 2026
deployment.apps/api scaled
ready/current/wanted: 4/4/4
NAME                   READY   STATUS    RESTARTS   AGE     IP          NODE
api-569f9cd48f-4qcr6   1/1     Running   0          8s      10.42.0.9   ip-10-40-1-21
api-569f9cd48f-cm46g   1/1     Running   0          4m32s   10.42.1.3   ip-10-40-1-22
api-569f9cd48f-jdhwq   1/1     Running   0          8s      10.42.1.5   ip-10-40-1-22
api-569f9cd48f-mcqvh   1/1     Running   0          4m32s   10.42.0.7   ip-10-40-1-21
```

Scale both down and hand the workers back to the autoscaler:

```
Thu Nov 26 02:14:39 EST 2026
deployment.apps/api scaled
ready/current/wanted: 2/2/2
Thu Nov 26 02:14:48 EST 2026
horizontalpodautoscaler.autoscaling/agents patched
ready/current/wanted: 2/2/2
Thu Nov 26 02:14:57 EST 2026
horizontalpodautoscaler.autoscaling/agents patched
NAME     REFERENCE           TARGETS         MINPODS   MAXPODS   REPLICAS
agents   Deployment/agents   cpu: 802%/70%   2         4         2
```

Node use at the peak (4 API + 4 workers, `kubectl top nodes`):

```
NAME            CPU(cores)   CPU(%)   MEMORY(bytes)   MEMORY(%)
ip-10-40-1-21   1391m        69%      6124Mi          78%
ip-10-40-1-22   989m         49%      4650Mi          59%
```

The full output of every step is in the ops bucket (`status/ops/` and `logs/data/jobs/`) and on the dev ops status
page (admins only).

## What we saw and what is open

- **The autoscaler works, and it reacted at once.** At 2:14:57 the workers went back to `auto` and the HPA raised
  them from 2 to 4 within seconds, because the two older workers each used about 0.8 CPU against a 0.1 CPU request
  (802 % of the request, target 70 %). Scale-down waits for 10 min of low CPU.
- **Why the workers used 0.8 CPU each: real chat work.** Other threads were testing on dev at the same time (their
  test accounts were confirmed at 2:08 and 2:11 AM). Step `20261126-29-k8s-status-settle` at 2:21 AM, with no chats
  running: all four workers at 2 to 106m CPU, autoscaler at 28 % of target, still 4 copies inside its 10 min
  scale-down window. So the CPU signal does follow the load.
- **A worker keeps about 1.7 GB after its first big job** (2:21 AM: the two older workers at 1.7 GB, the new ones at
  0.1 GB, all idle). The limit was 2 GB. On 14 Dec workers on both sites were indeed OOMKilled (exit 137) during
  large photo checks, which ended the running chat with "worker stopped". PR #428 raised the limit to 3 GB and
  capped glibc's malloc arenas (`MALLOC_ARENA_MAX=2`) and GDAL's block cache (`GDAL_CACHEMAX=256`); it is in release
  `v2026.12.14`.
- **Memory is the limit on these VMs.** eg-app-1 also runs app.earthgrep.com on compose and was at 78 % of 8 GB at
  the peak. Workers have a 2 GB limit each. Four workers fit; more need bigger VMs or the app stack moved off.
- **Deploy on merge** is done by the ops runner on the data box: after each merge to `main` that touches the dev
  stack, it runs `deploy.sh dev` (D46). **app.earthgrep.com** moved onto Kubernetes on 4 Dec (above).
