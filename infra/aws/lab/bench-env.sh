# Environment for scripts/bench.py on a lab VM, sourced by user `ubuntu`: `. ~/repo/infra/aws/lab/bench-env.sh`.
# The PostGIS DSN comes from Secrets Manager through the VM's role and is never printed (README section 4b).
set -a; . /opt/earthgrep/vm.env; set +a
export AWS_DEFAULT_REGION=us-west-2
pw=$(aws secretsmanager get-secret-value --secret-id earthgrep/shared/OSM_READER_PASSWORD --query SecretString --output text)
export EARTHGREP_OSM_DSN="postgresql://osm_reader:${pw}@${EG_DATA_HOST}:5433/osm"
unset pw
