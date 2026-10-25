# MS2 costs: CONUS 40 m cluster-index build

VM: `earthgrep-bench-c4d` (c4d-highmem-64-lssd, Spot, us-central1-b), **$1.74/h** [calc, from the Spot price used in
earlier runs]. Times are from the Compute Engine operations log (UTC).

| # | Start (UTC) | End (UTC) | Hours | Cost | What ended it |
|---|---|---|---|---|---|
| 1 | 2026-10-19 22:40:53 | 22:44:53 | 0.07 | $0.12 | Spot preemption 4 min after start; restart at 22:56 hit STOCKOUT (ZONE_RESOURCE_POOL_EXHAUSTED) |
| 2 | 2026-10-19 23:05:02 | 2026-10-20 00:09:11 | 1.07 | $1.86 | Spot preemption during pass 1b (750 of 1,537 tiles assigned); Scheduler restarted the VM at 00:10:03 |
| 3 | 2026-10-20 00:10:03 | 01:35:28 | 1.42 | $2.47 | build resumed 00:12:50, finished 01:12:42, verified 01:19:16; Scheduler paused 01:31, VM stopped (local SSD discarded: all outputs are in the bucket) |
| 4 | 2026-10-20 01:38:20 | ~01:59 | ~0.35 | ~$0.61 | Linus's extra request: MA/NJ/CT/RI recall with exact search and min-cells floors (10 min of it lost to a broken ssh retry loop on my side); stopped again, Scheduler still PAUSED |
| | | | **~2.91 h** | **~$5.06** | total, under the $15 cap |

Other costs:

- Cloud Scheduler job `earthgrep-c4d-autostart`: resumed 2026-10-19 ~22:58 UTC (it was PAUSED) so a preempted or
  stocked-out VM is restarted every 5 min during the build, as the plan requires. It restarted the VM after the
  00:09 preemption. **Paused again 2026-10-20 01:31 UTC** (state verified PAUSED) before the VM was stopped.
  Cost: within the free tier (3 jobs per billing account).
- GCS (`gs://earthgrep-dev-layers`, Standard, us-central1, $0.020/GiB-month): pass-1 chunks under
  `tmp-build/<build_id>/` (~400 GB) and the index under `index/l40-2024/<build_id>/` (~400 GB) cost about
  **$8/month each**. `tmp-build/` is kept for Linus to delete. Writes and same-region reads are free; reading the
  public AEF bucket is anonymous.

## Changes made on the VM (to restore later)

- **Crontab and the old `c10` watchdog: NOT changed.** Linus allowed commenting out the old `@reboot ... c10/hook.sh`
  line and stopping the `watchdog` tmux session. The watchdog would gracefully stop the VM after 3 h of uptime: no
  atlas unit and no heartbeat for 3 h, since the atlas finished on 18 Oct. Claude Code's auto-mode classifier blocked
  both actions, so nothing was touched. The build fit inside the window anyway: the clock restarted with the
  00:10 boot and the build finished 01:19. **Before the next long run on this VM, disable it by hand:**
  `tmux kill-session -t watchdog` and comment out the `@reboot sleep 60 && bash $HOME/c10/hook.sh ...` line.
- Added on the boot disk: `~/ms2/` (repo tarball, venv, run script, logs). No other files, services or cron lines.
