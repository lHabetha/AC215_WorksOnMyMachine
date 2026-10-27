# aws-320m: does the clustered, state-sharded index work on AWS (320 m now, 40 m later)?

Feasibility test before the AWS build (plan: "Earthgrep on AWS: the plan", 25 Oct 2026). One VM, the shape planned
for the search box, nothing else.

- **Machine:** i7ie.xlarge (4 vCPU, 32 GiB, 1 × 2.5 TB local NVMe), us-west-2, on-demand, $0.52/h.
  Self-terminates after `MAX_HOURS` (default 10) whatever happens. Budget: ~$5, cap $10.
- **Data:** AEF 2024 read in place from the Source Cooperative mirror (`s3://us-west-2.opendata.source.coop/tge-labs/aef/`,
  same region, anonymous). Nothing is downloaded in bulk.
- **Index:** the MS2 build code (`earthgrep_index.clusters`) unchanged: level 320 m, k = 4,096, one global centroid
  set, one shard per state (48 + DC, plus `US-NONE`).

## Steps (`vm/run.sh`, each resumable via a done-marker, results copied to S3 after every step)

| Step | What it measures |
|---|---|
| `build320` | read speed from the mirror (tiles/s, cells/s), k-means time, shard time, sizes |
| `recall320` | recall@50 and site overlap of the planned scan vs exact, small and large states and all of US |
| `serve320` + `load320` | HTTP search service: latency p50/p90/p99 and throughput at 1, 4, 16, 64, 128 parallel queries, cold (page cache dropped) and warm, for RI, MA, TX, US |
| `real40` | the real 40 m level for RI, MA, CO (k = 4,096): read speed at 40 m → full build time; recall at 40 m |
| `synth40` + `load40` | a synthetic index of the full CONUS 40 m size (each 320 m cell block written 64×, 5.4 B rows, ~385 GB) on the NVMe, so 0.4 % scans read the same bytes as the real thing; same load test, cold and warm |
| `limits` | concurrency raised until errors or p99 > 30 s; exact (100 %) scans; RAM, open files, disk throughput (`fio`) |

Results: `results/` on the VM, mirrored to `s3://$BUCKET/aws-320m/<run>/`, copied into this folder as `results/`
and summarised in `RESULTS.md`.

## Run

From the Mac, with the SSO profile `earthgrep-mgmt` logged in (`aws login --profile earthgrep-mgmt`):

    bash experiments/aws-320m/aws/launch.sh          # bucket, role, security group, instance; prints the instance id
    bash experiments/aws-320m/aws/status.sh          # instance state + last log lines (via S3)
    bash experiments/aws-320m/aws/teardown.sh        # terminate now (results stay in S3); --all also removes role/SG/bucket

Shell on the VM (no SSH, no open port): `aws ssm start-session --profile earthgrep-mgmt --target <instance-id>`.
