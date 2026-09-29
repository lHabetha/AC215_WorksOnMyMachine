#!/usr/bin/env bash
# Build Earthgrep-MS1-Proposal.pdf from proposal.html with headless Chrome.
# Works from any directory.
set -euo pipefail
cd "$(dirname "$0")"

CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OUT="Earthgrep-MS1-Proposal.pdf"

"$CHROME" --headless=new --disable-gpu --no-pdf-header-footer \
  --print-to-pdf="$PWD/$OUT" "file://$PWD/proposal.html" 2>/dev/null

echo "Wrote $PWD/$OUT"
pdfinfo "$OUT" | grep '^Pages:'
