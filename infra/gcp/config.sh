# Shared names for the infra/gcp scripts (sourced, not run). No secrets here.
# Every gcloud call uses the separate `earthgrep` configuration; the `default` one is never touched.
export CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep
PROJECT=earthgrep-dev
REGION=us-central1
ZONE=us-central1-a
NETWORK=default
BUCKET=earthgrep-dev-layers
REPO_SSH=git@github.com:lHabetha/WorksOnMyMachine.git
DEFAULT_BRANCH=${EG_BRANCH:-milestone2}

CORE_VM=eg-core
APP_VMS=(eg-app-1 eg-app-2)
CORE_SA=eg-core-sa@$PROJECT.iam.gserviceaccount.com
APP_SA=eg-app-sa@$PROJECT.iam.gserviceaccount.com
# Internal IPs of APP_VMS (ephemeral internal IPs survive stop/start). The Geo VM's pg_hba.conf admits exactly these.
APP_VM_IPS=(10.128.0.6 10.128.0.7)

# Geo VM: PostGIS with US OpenStreetMap (docs/ms2/geo.md). The data disk outlives the VM (auto-delete=no).
GEO_VM=eg-geo
GEO_SA=eg-geo-sa@$PROJECT.iam.gserviceaccount.com
GEO_DISK=eg-geo-data
GEO_DISK_TYPE=${EG_GEO_DISK_TYPE:-pd-ssd}         # hyperdisk-balanced where the regional SSD quota is too small
GEO_DISK_SIZE=${EG_GEO_DISK_SIZE:-500GB}
GEO_DISK_IOPS=${EG_GEO_DISK_IOPS:-15000}          # hyperdisk-balanced only (baseline 3000 is free)
GEO_DISK_THROUGHPUT=${EG_GEO_DISK_THROUGHPUT:-400} # MiB/s, hyperdisk-balanced only (baseline 140 is free)

INFRA_GCP_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# gcloud's Python tries IPv6 first; where IPv6 to Google is black-holed, IAP SSH fails and API calls stall ~75 s.
# This makes it try IPv4 first (ipv4/sitecustomize.py; SITEPACKAGES=1 lets gcloud's Python load it).
# Set EG_GCLOUD_IPV6_FIRST=1 to switch it off.
if [ -z "${EG_GCLOUD_IPV6_FIRST:-}" ]; then
  export CLOUDSDK_PYTHON_SITEPACKAGES=1
  export PYTHONPATH="$INFRA_GCP_DIR/ipv4${PYTHONPATH:+:$PYTHONPATH}"
fi

gc() { gcloud --project "$PROJECT" --quiet "$@"; }
# Run a command on a VM over IAP (no public SSH port needed).
on_vm() { local vm=$1; shift; gc compute ssh "$vm" --zone "$ZONE" --tunnel-through-iap --command "$*"; }
