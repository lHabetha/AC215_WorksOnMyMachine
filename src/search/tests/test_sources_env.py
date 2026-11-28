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


def test_sync_scripts_read_values_with_spaces():
    """27 Nov 2026: index-sync.sh and history-sync.sh `source`d the settings, so the switch's
    EARTHGREP_INDEX_PREFIXES=a b c ran "b" as a command, and set -e stopped history-sync before it removed anything.
    Run each script's reading block on the real file under set -euo pipefail and check the values it sets."""
    import shlex
    import subprocess

    env_file = (REPO / "infra/aws/search/sources.env").read_text()
    want = dict(ln.split("=", 1) for ln in env_file.splitlines() if re.match(r"^EARTHGREP_[A-Z0-9_]+=", ln))
    for f in (VM / "index-sync.sh", VM / "history-sync.sh"):
        text = f.read_text()
        sourced = re.search(r"source <\(grep -E '\^EARTHGREP_[^']*' \"\$REPO/infra/aws/search/sources", text)
        assert not sourced, f"{f.name} sources sources.env"
        m = re.search(r'if \[ -f "\$REPO/infra/aws/search/sources\.env" \]; then\n.*?\nfi\n', text, re.S)
        assert m, f"{f.name}: no reading block"
        prints = "".join(f'printf "%s=%s\\n" {k} "${k}"\n' for k in want)
        script = f"set -euo pipefail\nREPO={shlex.quote(str(REPO))}\n{m.group(0)}{prints}"
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout
        got = dict(ln.split("=", 1) for ln in out.splitlines())
        assert got == want, f.name


def test_reading_block_keeps_spaces(tmp_path):
    """The same block on a value with spaces and an '=' in it."""
    import subprocess

    d = tmp_path / "infra/aws/search"
    d.mkdir(parents=True)
    (d / "sources.env").write_text("# c\nEARTHGREP_A=x y z\nEARTHGREP_B=k=v\nEARTHGREP_C=\n")
    block = r'if \[ -f "\$REPO/infra/aws/search/sources\.env" \]; then\n.*?\nfi\n'
    m = re.search(block, (VM / "history-sync.sh").read_text(), re.S)
    assert m
    show = 'echo "$EARTHGREP_A|$EARTHGREP_B|$EARTHGREP_C"'
    script = f"set -euo pipefail\nREPO={tmp_path}\nEARTHGREP_C=old\n{m.group(0)}{show}"
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.strip()
    assert out == "x y z|k=v|"
