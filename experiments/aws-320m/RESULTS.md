# aws-320m results (25–26 Oct 2026, us-west-2)

Runs (raw files in `results/<run>/`, summaries below):
`20261026T001545Z` i7ie.xlarge (4 vCPU) full test, `20261026T050541Z` i7ie.12xlarge (48 vCPU) full test,
`20261026T054617Z` / `20261026T054725Z` S3 read bench (4 / 12 vCPU), `20261026T060233Z` world-build pipeline test
(RI + Uruguay + Netherlands, 2017 + 2025, 40 m + 320 m).

## Reading the AEF mirror (readprobe, i7ie.xlarge)

| | 320 m, 16 parallel | 40 m, 4 parallel |
|---|---|---|
| CDN (data.source.coop) | 18 tiles/s | 0.41 tiles/s |
| S3 bucket direct (path style) | **47 tiles/s** | **1.0 tile/s** |

The direct bucket is ~2.5× faster; set `EARTHGREP_SOURCECOOP_BASE=https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/`.

## 320 m CONUS index (k = 4,096, one shard per state)

Build on 4 vCPU: 52 min (read 1,537 tiles 45 s, k-means 38 min, assign 12 min, shard 17 s); 83.7 M cells; verify passes.
Recall@50 vs exact with the service rule (0.4 %, at least 655,360 cells): 1.00 for RI, MA, CO, TX; 0.999 US-wide.

| HTTP search, 4 vCPU | one at a time | max throughput | 256 in parallel |
|---|---|---|---|
| Rhode Island | 34 ms | 30 q/s | 0 errors |
| Texas / US-wide | 107 ms | 12 q/s | 0 errors, p99 31 s |

## 40 m (real states + synthetic full-size indexes, 48 vCPU)

Real 40 m RI/MA/CO with k = 4,096: recall@50 1.00 / 1.00 / 0.983 with the service rule.
Synthetic CONUS 40 m (each 320 m block written 64×, 385 GB) and world size (×300, ~1.8 TB) on i7ie.12xlarge:

| Query | warm | cold | throughput |
|---|---|---|---|
| state (RI, MA, TX) | 80–105 ms | 75–165 ms | 18–20 q/s |
| US-wide, 20 M cells (1.3 GB) | 350 ms | 510 ms | 3.6 q/s |
| world size, 94 M cells (6 GB) | 1.5 s | 1.9 s | 0.8 q/s |
| exact US, 4.9 B cells (312 GB) | 90 s | | |

No errors at any concurrency; latency grows by queueing. Throughput ≈ 1.5–1.9 M cells/s per vCPU.

## S3 read speed (parallel GETs of 24–64 MB objects into one box)

| | 4 vCPU | 12 vCPU |
|---|---|---|
| 1.5 GB | 3.8–5.4 s | 2.5–3 s |
| 7 GB | 7–7.5 s | 5–6 s |
| 40 GB | 81 s (disk-bound) | ≈ 2 GB/s |

## World build pipeline test (i7ie.3xlarge)

RI + UY + NL, 2017 and 2025: 40 m unit ~8.6 min, 320 m ~1 min; source bytes match, 4,200/4,200 sampled cells in their
region polygon, southern hemisphere correct. The full run (9 years, 590 regions) found 53 equator tiles that AEF
stores in both hemispheres' grids; cells beyond the equator are now dropped (`earthgrep.grid.in_hemisphere`).
Full run: 1.97 TB (40 m) + 31 GB (320 m) per year; the 40 m assign step runs at ~2.8 M cells/s per box and does not
speed up beyond ~64 vCPU.
