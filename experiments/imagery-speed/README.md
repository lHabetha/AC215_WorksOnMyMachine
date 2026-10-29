# Imagery-check speed (29 Oct 2026)

How fast the agent's image checks (`tool_inspect_places`: fetch a chip, ask Haiku) run on an App VM, and what each
fix buys. Results and the recommendation: [docs/imagery.md, "Speed of image checks"](../../docs/imagery.md).

`bench.py` runs inside the dev stack's agents container on eg-app-1, so it uses the production code
(`earthgrep_tools.imagery_chip`, the router, the harness's vision prompt). Not a uv project and not run by CI.

| Script | What |
|---|---|
| `vm-chips.sh <src> <out> azure\|aws` | chips/s for NAIP, Sentinel-2 and Bavaria (de_by) at 8/16/32 in flight, 400 m and 2 km; `aws` reads NAIP from `s3://naip-visualization` through a `{item id: presigned URL}` map |
| `vm-phase2.sh <src> <out>` | CPU breakdown of a chip, encodings, Haiku rate-limit headers and calls/s at 16/32/64, end to end 100 and 500 checks |
| `vm-phase3.sh <src> <out>` | the same with JPEG chips (`--jpeg 85`) on the same points as the PNG baseline |

Run from a laptop with `aws login --profile earthgrep-mgmt`: copy `bench.py` and the script to
`s3://earthgrep-data-094028239533-usw2/imagery/bench/` (the App VM role reads `imagery/`), then SSM `AWS-RunShellScript`
on one App VM: `aws s3 cp <src>/vm-X.sh /tmp/ && bash /tmp/vm-X.sh <src> s3://earthgrep-ops-094028239533-usw2/logs/app/imgbench/<ts>`
(results go to the ops bucket's `logs/app/`, which the role may write). Chip caches stay out of the numbers: the
tools cache is in memory (`redis_url=None`) and each run uses its own slice of `points.json`.

Gotcha: `aws login` sessions last 15 minutes, and presigned URLs stop working when the session that signed them
expires, whatever `ExpiresIn` says. The `aws` phase had to finish within one session.

Raw results: `s3://earthgrep-ops-094028239533-usw2/logs/app/imgbench/20261029T203223Z/` (results-azure, results-aws,
results-phase2, results-phase3 `.jsonl`; every line has a `run_id`). The Haiku part made ~3,600 calls for ~$0.35.
