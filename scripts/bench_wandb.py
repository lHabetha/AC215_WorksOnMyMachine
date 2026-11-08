"""Uploads one bench run directory (scripts/bench.py: run.json + results.jsonl) to Weights & Biases as one W&B run.

    uv run --group bench python scripts/bench_wandb.py bench-runs/<run> [--project earthgrep-bench] [--entity TEAM]

Needs `wandb login` once (or WANDB_API_KEY). Config: target, build, label, prompt set, truth and prompt versions,
repeat; summary: macro precision / recall / precision_yes, pass rate, cost, minutes; a table with one row per
(query, repeat); the two files as an artifact. Writes the run URL into run.json (`wandb_url`). Only the standard
library and wandb, so it can also run under another Python (`uv run --no-project --python 3.12 --with wandb ...`)
if wandb does not install on the workspace's Python.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

COLUMNS = ("name", "repeat", "pass", "precision", "recall", "precision_yes", "shown", "hits", "held_out", "examples",
           "examples_accepted", "rounds", "unresolved", "seconds", "cost_usd", "kind", "job_id")  # fmt: skip


def upload(run_dir: Path, project: str, entity: str | None) -> str:
    import wandb

    meta: dict[str, Any] = json.loads((run_dir / "run.json").read_text())
    rows = [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines() if line.strip()]
    config = {k: meta.get(k) for k in ("target", "build", "label", "prompts_module", "truth_version",
                                       "prompt_version_local", "repeat", "features")}  # fmt: skip
    run = wandb.init(project=project, entity=entity, name=run_dir.name, config=config, dir=str(run_dir))
    quality = meta.get("quality") or {}
    run.summary.update({
        "pass_rate": meta["passed"] / meta["runs"] if meta.get("runs") else None,
        "macro_precision": quality.get("macro_precision"),
        "macro_recall": quality.get("macro_recall"),
        "macro_precision_yes": quality.get("macro_precision_yes"),
        "cost_usd": meta.get("cost_usd"),
        "minutes": meta.get("minutes"),
        "runs": meta.get("runs"),
    })  # fmt: skip
    table = wandb.Table(columns=list(COLUMNS), data=[[r.get(c) for c in COLUMNS] for r in rows])
    run.log({"results": table})
    art = wandb.Artifact(f"bench-run-{run_dir.name}", type="bench-run")
    art.add_file(str(run_dir / "run.json"))
    art.add_file(str(run_dir / "results.jsonl"))
    run.log_artifact(art)
    url = str(run.url)
    run.finish()
    (run_dir / "run.json").write_text(json.dumps(meta | {"wandb_url": url}, indent=1))
    return url


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--project", default="earthgrep-bench")
    ap.add_argument("--entity", default=None)
    a = ap.parse_args()
    print(upload(Path(a.run_dir), a.project, a.entity))
    return 0


if __name__ == "__main__":
    sys.exit(main())
