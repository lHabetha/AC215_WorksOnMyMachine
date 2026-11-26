"""infra/aws/search/sources.env reaches the search service and the sync scripts only through each script's
`grep -E '^EARTHGREP_...='` filter. Every setting in the file must pass every filter (26 Nov 2026:
EARTHGREP_COLD_FROM_S3 has a digit, the filter was [A-Z_]+, and the switch silently never reached the container)."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
VM = REPO / "infra" / "aws" / "search" / "vm"
SCRIPTS = [VM / "deploy-search.sh", VM / "index-sync.sh", VM / "history-sync.sh"]


def filters() -> list[tuple[Path, str]]:
    out = []
    for f in SCRIPTS:
        for m in re.finditer(
            r"grep -E '(\^EARTHGREP_[^']*)' \"\$(?:DIR/repo|REPO)/infra/aws/search/sources\.env\"", f.read_text()
        ):
            out.append((f, m.group(1)))
    return out


def test_every_setting_passes_every_filter():
    lines = [ln for ln in (REPO / "infra/aws/search/sources.env").read_text().splitlines() if re.match(r"^[A-Z]", ln)]
    assert any(ln.startswith("EARTHGREP_COLD_FROM_S3=") for ln in lines)
    found = filters()
    assert {f for f, _ in found} == set(SCRIPTS)
    for f, pattern in found:
        for ln in lines:
            assert re.match(pattern, ln), f"{f.name}: {pattern!r} drops {ln!r}"
