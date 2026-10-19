# Chains run unattended on earthgrep-bench-c4d, night of 15 Oct 2026

Copied from the VM's home directory for provenance; each ran through `scripts/bg.sh` (log and exit code in
`~/bg/<name>.log|.exit` on the VM). Run ids are hard-coded on purpose: they are the inputs these runs used.

- `esweeps-l40.sh`: Phase E timing (int8 brute force, pca32-b4, sign64, pca24-b4); ran as `esweeps-l40` (stopped
  after the third code review found two timing biases) and again as `esweeps-l40-b` (07:48-09:02 UTC, all steps 0).
- `fsweeps-l40-k16384.sh`: Phase F timing for k = 16384; `fsweeps-l40-k16384-b` was stopped at 09:24 during its first
  IVF build (single-threaded, ~40 min per build) and replaced by `night2.sh` after the build was parallelised.
- `night2.sh`: the rest of the night in the owner's priority order (F k = 16384, assignment k = 65536 + 4096 in one
  pass, k = 4096 land-type map, F k = 65536), from 09:29 UTC.
