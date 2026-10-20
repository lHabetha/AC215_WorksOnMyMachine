#!/usr/bin/env bash
# PRINTS the commands that delete the serving infrastructure; it never runs them. Copy what you mean to delete.
# Deleting eg-core loses Redis + Postgres data since the last backup (gs://earthgrep-dev-layers/backups/postgres/)
# and its local index copy (the index itself stays in the bucket).
source "$(dirname "$0")/config.sh"
cat <<EOF
# VMs (boot disks are deleted with them)
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute instances delete $CORE_VM ${APP_VMS[*]} --zone $ZONE --project $PROJECT
# Firewall rules
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute firewall-rules delete eg-allow-iap-ssh eg-allow-app-to-core --project $PROJECT
# Bucket bindings + service accounts
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud storage buckets remove-iam-policy-binding gs://$BUCKET --member serviceAccount:$CORE_SA --role roles/storage.objectViewer
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud storage buckets remove-iam-policy-binding gs://$BUCKET --member serviceAccount:$CORE_SA --role roles/storage.objectCreator --all
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud iam service-accounts delete $CORE_SA --project $PROJECT
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud iam service-accounts delete $APP_SA --project $PROJECT
# (project-level logging/monitoring bindings of deleted service accounts are cleaned up by IAM automatically)
EOF
