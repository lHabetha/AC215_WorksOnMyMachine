"""Writes a Markdown summary of a pytest run for the GitHub job summary (ci.yml).

Reads the JUnit XML that `pytest --junitxml` writes and the Cobertura XML that `pytest --cov-report=xml` writes, and
prints the test counts, the total coverage and coverage per component (`src/<component>/`). Standard library only, so
it runs without the workspace synced:

    python3 scripts/ci/test_summary.py pytest.xml coverage.xml >> "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path


def tests_line(junit: Path) -> str:
    """One line with passed, failed, errors, skipped and wall time over every test suite in the file."""
    root = ET.parse(junit).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    total = failed = errors = skipped = 0
    seconds = 0.0
    for s in suites:
        total += int(s.get("tests", 0))
        failed += int(s.get("failures", 0))
        errors += int(s.get("errors", 0))
        skipped += int(s.get("skipped", 0))
        seconds += float(s.get("time", 0))
    passed = total - failed - errors - skipped
    mark = "✅" if failed + errors == 0 else "❌"
    return (
        f"{mark} **{passed:,} passed**, {failed} failed, {errors} errors, {skipped} skipped "
        f"(network tests deselected) in {seconds:.0f} s"
    )


def coverage_table(cobertura: Path) -> list[str]:
    """Total statement coverage, then one row per component, from the per-line hits in the Cobertura file."""
    root = ET.parse(cobertura).getroot()
    valid: dict[str, int] = defaultdict(int)
    covered: dict[str, int] = defaultdict(int)
    for cls in root.iter("class"):
        # filenames are relative to src/ (the coverage source): "<component>/<package>/<module>.py"
        component = cls.get("filename", "?").split("/", 1)[0]
        for line in cls.iter("line"):
            valid[component] += 1
            covered[component] += int(line.get("hits", "0")) > 0
    total_valid, total_covered = sum(valid.values()), sum(covered.values())
    rows = [
        f"**Coverage {100 * total_covered / max(total_valid, 1):.1f} %** of {total_valid:,} statements "
        "(floor 70 %, `[tool.coverage.report]` in `pyproject.toml`)",
        "",
        "| component | statements | coverage |",
        "|---|---:|---:|",
    ]
    for comp in sorted(valid, key=lambda c: -valid[c]):
        rows.append(f"| `{comp}` | {valid[comp]:,} | {100 * covered[comp] / max(valid[comp], 1):.0f} % |")
    return rows


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    junit, cobertura = Path(argv[1]), Path(argv[2])
    out = ["### Unit and integration tests (pytest)", ""]
    out.append(tests_line(junit) if junit.exists() else "No JUnit report (pytest did not run).")
    out.append("")
    out.extend(coverage_table(cobertura) if cobertura.exists() else ["No coverage report."])
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
