# infra/

Scripts and manifests for cloud resources. Empty until the team GCP project exists (`docs/CONTEXT.md` §13).

Planned:
- MS2: `gcloud` scripts for the bucket (`earthgrep-<env>`, DVC remote) and the first VM that holds the layers and the index (`docs/speed-plan.md` Path B).
- MS3: Cloud Run services, Cloud Logging, Vertex AI pipeline for probes.
- MS5: GKE manifests and the deploy-on-merge workflow.

No credentials or project ids in this directory; use `.env` and GitHub / GCP secrets.
