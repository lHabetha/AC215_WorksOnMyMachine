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

INFRA_GCP_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

gc() { gcloud --project "$PROJECT" --quiet "$@"; }
# Run a command on a VM over IAP (no public SSH port needed).
on_vm() { local vm=$1; shift; gc compute ssh "$vm" --zone "$ZONE" --tunnel-through-iap --command "$*"; }
