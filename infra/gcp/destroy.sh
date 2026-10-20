#!/usr/bin/env bash
# PRINTS the commands that delete the serving infrastructure; it never runs them. Copy what you mean to delete.
# Deleting eg-core loses Redis + Postgres data since the last backup (gs://earthgrep-dev-layers/backups/postgres/)
# and its local index copy (the index itself stays in the bucket).
# Deleting the Geo data disk loses the imported OpenStreetMap database; the extract stays in gs://$BUCKET/osm/.
source "$(dirname "$0")/config.sh"
cat <<EOF
# VMs (boot disks are deleted with them)
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute instances delete $CORE_VM ${APP_VMS[*]} --zone $ZONE --project $PROJECT
# Geo VM, then its data disk (kept on VM delete: auto-delete=no)
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute instances delete $GEO_VM --zone $ZONE --project $PROJECT
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute disks delete $GEO_DISK --zone $ZONE --project $PROJECT
# Firewall rules
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute firewall-rules delete eg-allow-iap-ssh eg-allow-app-to-core eg-allow-app-to-geo --project $PROJECT
# Bucket bindings + service accounts
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud storage buckets remove-iam-policy-binding gs://$BUCKET --member serviceAccount:$CORE_SA --role roles/storage.objectViewer
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud storage buckets remove-iam-policy-binding gs://$BUCKET --member serviceAccount:$CORE_SA --role roles/storage.objectCreator --all
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud iam service-accounts delete $CORE_SA --project $PROJECT
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud iam service-accounts delete $APP_SA --project $PROJECT
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud storage buckets remove-iam-policy-binding gs://$BUCKET --member serviceAccount:$GEO_SA --role roles/storage.objectViewer
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud storage buckets remove-iam-policy-binding gs://$BUCKET --member serviceAccount:$GEO_SA --role roles/storage.objectCreator --all
CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud iam service-accounts delete $GEO_SA --project $PROJECT
# (project-level logging/monitoring bindings of deleted service accounts are cleaned up by IAM automatically)
EOF
