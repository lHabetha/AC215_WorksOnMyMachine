# eg-app-N boot (GCE startup-script = vm/common.sh + this file, see create.sh). Identical on every App VM; only the
# VM name differs. Runs as root at every boot: Docker, deploy key, .env defaults, then the `app` profile
# (api, agents, whoami, and cloudflared once CLOUDFLARE_TUNNEL_TOKEN is set).

common_boot
if repo_ready; then
  "$REPO_DIR/infra/gcp/vm/deploy-vm.sh" --boot || log "deploy-vm --boot failed (secrets missing?)"
else
  log "repo not cloned yet: add the deploy key in GitHub, then run infra/gcp/deploy.sh $VM_NAME"
fi
log "startup done"
