# Shared settings (every script here sources this file). Set these in your shell first:
#   MA_OWNER     your name, e.g. nic: tags your server and names your S3 work folder (required)
#   AWS_PROFILE  your Earthgrep profile (default: earthgrep)
#   MA_HOME      the local work folder (default: ~/earthgrep-work/ma-data). Not in git.
#   MA_PY        a Python with the packages in README.md (default: python3)
set -euo pipefail
: "${MA_OWNER:?set MA_OWNER to your name, for example: export MA_OWNER=nic}"
[[ "$MA_OWNER" =~ ^[a-z][a-z0-9]{1,15}$ ]] || { echo "MA_OWNER: small letters and digits only"; exit 1; }
export AWS_PROFILE="${AWS_PROFILE:-earthgrep}" AWS_REGION=us-west-2 AWS_PAGER=""
MA_HOME="${MA_HOME:-$HOME/earthgrep-work/ma-data}"
MA_PY="${MA_PY:-python3}"
OPS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODE="$(dirname "$OPS")"
BUCKET=earthgrep-data-094028239533-usw2
WORK="s3://$BUCKET/research/ma-$MA_OWNER"         # yours (the server's role can only write under research/)
INPUTS="s3://$BUCKET/research/ma-night"           # the overnight session's inputs: read only, never write here
STAMP="$(date +%Y%m%dT%H%M%S)"
mkdir -p "$MA_HOME"
[ "$(aws sts get-caller-identity --query Account --output text)" = 094028239533 ] || { echo "wrong AWS account"; exit 1; }
