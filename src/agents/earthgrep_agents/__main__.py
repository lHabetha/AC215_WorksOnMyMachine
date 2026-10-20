"""python -m earthgrep_agents [--check]: run the arq worker, or check its health (see worker.py)."""

import sys

from arq.worker import check_health, run_worker

from earthgrep_agents.worker import WorkerSettings


def main() -> None:
    if "--check" in sys.argv[1:]:
        sys.exit(check_health(WorkerSettings))  # ty: ignore[invalid-argument-type]
    run_worker(WorkerSettings)  # ty: ignore[invalid-argument-type]


if __name__ == "__main__":
    main()
