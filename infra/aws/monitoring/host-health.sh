#!/usr/bin/env bash
# One small event per timer tick. No names, prompts, environment or raw Docker logs.
set -euo pipefail
umask 027
timestamp=$(date -u +%FT%TZ)
run_id="host-health-$(date -u +%Y%m%dT%H%M%SZ)-$$"
log_file="${EG_MONITORING_HEALTH_LOG:-/var/log/earthgrep-monitoring/health.log}"
docker_bin="${EG_MONITORING_DOCKER_BIN:-docker}"

if states=$("$docker_bin" ps --all --format '{{.State}}|{{.Status}}' 2>/dev/null); then
  read -r total running unhealthy < <(printf '%s\n' "$states" | awk -F'|' '
    NF == 2 { total++; if ($1 == "running") running++; if ($2 ~ /\(unhealthy\)/) unhealthy++ }
    END { print total+0, running+0, unhealthy+0 }')
  # A reachable daemon cannot prove the intended services are present or healthy.
  state=unknown
  if [ "$running" -eq 0 ]; then state=no_running; fi
  if [ "$unhealthy" -gt 0 ]; then state=degraded; fi
  printf '{"timestamp":"%s","run_id":"%s","source":"docker_health","collection_status":"ok","status":"%s","containers_total":%d,"containers_running":%d,"containers_unhealthy":%d}\n' \
    "$timestamp" "$run_id" "$state" "$total" "$running" "$unhealthy" >>"$log_file"
else
  # Unavailable is not a healthy zero; suppress command stderr which may contain host details.
  printf '{"timestamp":"%s","run_id":"%s","source":"docker_health","collection_status":"error","status":"unknown","error_code":"docker_unavailable","containers_total":null,"containers_running":null,"containers_unhealthy":null}\n' \
    "$timestamp" "$run_id" >>"$log_file"
  exit 1
fi
