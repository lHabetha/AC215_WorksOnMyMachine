"""Isolated monitoring project: never import the application infrastructure program."""

import runpy
from pathlib import Path

import pulumi

if pulumi.get_project() != "earthgrep-monitoring":
    raise ValueError("Monitoring must use the separate earthgrep-monitoring project")

runpy.run_path(str(Path(__file__).resolve().parents[2] / "monitoring.py"))
