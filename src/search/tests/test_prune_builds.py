"""infra/aws/search/vm/prune-builds.sh keeps the build the search service loads in each layer directory (the same rule
as earthgrep_search.index.resolve_build_dir) and removes the other finished builds; nothing else."""

import subprocess
from pathlib import Path

from earthgrep_search.index import resolve_build_dir

SCRIPT = Path(__file__).resolve().parents[3] / "infra" / "aws" / "search" / "vm" / "prune-builds.sh"


def _build(root: Path, layer: str, name: str, manifest: bool = True) -> Path:
    d = root / layer / name
    d.mkdir(parents=True)
    if manifest:
        (d / "manifest.json").write_text("{}")
    (d / "US-RI.bin").write_bytes(b"x")
    return d


def test_keeps_the_served_build_only(tmp_path: Path) -> None:
    old = _build(tmp_path, "l40-2025", "aef-v1-2025-l40-k65536-ae-20261026T062643Z")
    new = _build(tmp_path, "l40-2025", "aef-v1-2025-l40-k65536-rc-20261126T201436Z")
    half = _build(tmp_path, "l40-2025", "aef-v1-2025-l40-k65536-zz-20261201T000000Z", manifest=False)
    one = _build(tmp_path, "l320-2019", "only")
    hist = _build(tmp_path, "history", "h-old")
    pinned_old = _build(tmp_path, "l320-2025", "b-20261101")
    pinned = _build(tmp_path, "l320-2025", "a-20261001")
    (tmp_path / "l320-2025" / "current").symlink_to("a-20261001")
    served = {layer: resolve_build_dir(tmp_path, layer) for layer in ("l40-2025", "l320-2019", "l320-2025")}

    dry = subprocess.run(["bash", str(SCRIPT), str(tmp_path), "--dry-run"], capture_output=True, text=True, check=True)
    assert "would remove" in dry.stdout
    assert old.exists()
    assert pinned_old.exists()

    subprocess.run(["bash", str(SCRIPT), str(tmp_path)], capture_output=True, text=True, check=True)
    assert not old.exists()
    assert not pinned_old.exists()
    for kept in (new, half, one, hist, pinned):
        assert kept.exists(), kept
    assert {layer: resolve_build_dir(tmp_path, layer) for layer in served} == served
