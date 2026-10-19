"""The cluster10m pipeline: steps in priority order, each under a timeout, logged, uploaded, resumable.

    python -m c10.driver [--smoke]

A step is done when BUCKET/steps/<name>.ok exists; done steps are skipped. Before a step runs, the local products of
its dependencies are made available (a reboot wipes the local SSD): fetched from the bucket where the step uploads
them (sample, centroids, exact reference), else the dependency is re-run (setup, subset read, assignment, layout; all
of them skip work already on disk). A failed step is retried once (not after a timeout); steps that depend on a
failed step are skipped, the others still run. After every step: its log, exit code and status JSON, REPORT.md and
the result JSONs go to the bucket.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from c10.common import BUCKET, DATA, fetch, log, upload, write_json

HOME = Path.home()
SEEDS = HOME / "repo/experiments/bench-40m/seeds/seeds-v2-queries.json"
L320 = Path("/mnt/data/layers/2024/l320")


def py(*args: str) -> list[str]:
    return [sys.executable, "-m", *args]


@dataclass
class Step:
    name: str
    minutes: int
    cmd: list[str]
    deps: list[str] = field(default_factory=list)
    local: list[Path] = field(default_factory=list)  # products later steps read from the local SSD
    fetchable: dict[str, Path] = field(default_factory=dict)  # bucket rel path -> local path
    uploads: dict[str, Path] = field(default_factory=dict)  # bucket rel path -> local file or dir
    blas: int = 1  # BLAS threads: 64 where FAISS brute-force search runs (it parallelises through BLAS)


def steps(smoke: bool) -> list[Step]:
    n, sub, blocks = ("2000000", "500000", "1") if smoke else ("100000000", "25000000", BLOCKS)
    k1, k2 = ("1024", "2048") if smoke else ("65536", "131072")
    niter = "4" if smoke else "25"
    max_tiles = ["--max-tiles", "6"] if smoke else []
    sample = DATA / "sample"
    sub_file = sample / f"sub-{sub}.npy"

    def train(label: str, k: str, extra: list[str], deps: list[str]) -> Step:
        out = DATA / f"train-{label}"
        return Step(f"train_{label}", 60 if smoke else (720 if k == k2 else 480),
                    py("c10.train", "--k", k, "--niter", niter, "--out", str(out), *extra), deps,
                    local=[out / f"centroids-k{k}.npy"],
                    fetchable={f"train-{label}/centroids-k{k}.npy": out / f"centroids-k{k}.npy"},
                    uploads={f"train-{label}": out}, blas=64)

    def chain(label: str, k: str) -> list[Step]:
        cents = DATA / f"train-{label}" / f"centroids-k{k}.npy"
        lay = DATA / "work" / f"layout-{label}"
        return [
            Step(f"assign_{label}", 60 if smoke else 720, py("c10.assign", "--label", label, "--centroids", str(cents)),
                 [f"train_{label}", "subset"], local=[DATA / "work" / f"assign-{label}" / "assign.json"], blas=64),
            Step(f"layout_{label}", 30 if smoke else 300, py("c10.layout", "--label", label), [f"assign_{label}"],
                 local=[lay / "layout.json"]),
            Step(f"eval_{label}", 30 if smoke else 240,
                 py("c10.evalivf", "--label", label, "--centroids", str(cents), "--exact", str(EXACT_NPZ)),
                 [f"layout_{label}", "exact"]),
        ]

    return [
        Step("setup", 30, ["bash", "-c", f"bash {HOME}/repo/experiments/bench-40m/vm/setup.sh && mkdir -p {L320} && "
                           f"gcloud storage rsync --recursive gs://earthgrep-dev-layers/layers/2024/l320 {L320}"],
             local=[L320]),
        Step("probe", 30, py("c10.probe", "--out", str(DATA / "step0-probe.json")), ["setup"],
             uploads={"step0-probe.json": DATA / "step0-probe.json"}, blas=64),
        Step("sample", 60 if smoke else 240, py("c10.sample", "--n", n, "--sub", sub, "--blocks", blocks,
                                                "--threads", "256"), ["setup"],
             local=[sample / "sample-int8.npy", sub_file],
             fetchable={f"sample/{f}": sample / f for f in ("sample-int8.npy", "sample-ids.npy", sub_file.name,
                                                            "sample.json", "tiles.json")},
             uploads={f"sample/{f}": sample / f for f in ("sample-int8.npy", "sample-ids.npy", sub_file.name,
                                                          "sample.json", "tiles.json")}),
        train(f"k{k1}", k1, [], ["sample"]),
        Step("subset", 30 if smoke else 240, py("c10.subset", "--seeds", str(SEEDS), "--workers", "24", *max_tiles),
             ["setup"], local=[DATA / "subset.json"], uploads={"subset.json": DATA / "subset.json"}),
        *chain(f"k{k1}", k1),
        Step("exact", 30 if smoke else 240, py("c10.exactstep", "--seeds", str(SEEDS)), ["subset"],
             local=[DATA / "exact.json", EXACT_NPZ], fetchable={"exact/exact.npz": EXACT_NPZ}),
        train(f"k{k2}", k2, [], ["sample"]),
        *chain(f"k{k2}", k2),
        train(f"k{k1}-sub{sub}", k1, ["--sub", str(sub_file)], ["sample"]),
        *chain(f"k{k1}-sub{sub}", k1),
    ]


BLOCKS = "32"
EXACT_NPZ = DATA / "exact-local" / "exact.npz"


def bucket_has(rel: str) -> bool:
    if not BUCKET:
        return False
    return subprocess.run(["gcloud", "storage", "ls", f"{BUCKET}/{rel}"], capture_output=True).returncode == 0


def mark_ok(name: str) -> None:
    f = DATA / "steps" / f"{name}.ok"
    f.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    upload(f, f"steps/{name}.ok")


def run(step: Step) -> int:
    if step.name.startswith("layout_"):  # one cluster-ordered copy at a time: the previous k's has been evaluated
        for d in (DATA / "work").glob("layout-*"):
            if d.name != "layout-" + step.name.removeprefix("layout_"):
                log("free ssd", removing=str(d))
                shutil.rmtree(d)
    logf = DATA / "logs" / f"{step.name}.log"
    logf.parent.mkdir(parents=True, exist_ok=True)
    status = {"status": "running", "start": time.time(), "cmd": step.cmd}
    write_json(DATA / "steps" / f"{step.name}.json", status)
    rc = 1
    for attempt in (1, 2):
        with logf.open("a") as fh:
            fh.write(f"== attempt {attempt} {time.strftime('%FT%TZ', time.gmtime())}\n")
            fh.flush()
            try:
                env = os.environ | {"OPENBLAS_NUM_THREADS": str(step.blas), "OMP_NUM_THREADS": str(step.blas)}
                rc = subprocess.run(step.cmd, stdout=fh, stderr=subprocess.STDOUT, timeout=step.minutes * 60,
                                    env=env).returncode
            except subprocess.TimeoutExpired:
                rc = 124
        if rc in (0, 124):
            break
    status |= {"status": "ok" if rc == 0 else f"failed ({rc}{', timeout' if rc == 124 else ''})", "end": time.time(),
               "exit_code": rc}
    write_json(DATA / "steps" / f"{step.name}.json", status)
    (DATA / "steps" / f"{step.name}.exit").write_text(str(rc))
    if rc == 0:
        for rel, p in step.uploads.items():
            if p.exists():
                upload(p, rel)
        if step.name == "exact":
            ex = json.loads((DATA / "exact.json").read_text())
            EXACT_NPZ.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ex["exact"], EXACT_NPZ)
    return rc


def publish() -> None:
    subprocess.run([sys.executable, "-m", os.environ.get("C10_REPORT", "c10.report")], check=False)
    for rel, p in (("REPORT.md", DATA / "REPORT.md"), ("steps", DATA / "steps"), ("logs", DATA / "logs")):
        if p.exists():
            try:
                upload(p, rel)
            except subprocess.CalledProcessError as e:
                log("upload failed", what=rel, error=str(e))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--smoke", action="store_true")
    args = p.parse_args()
    execute(steps(args.smoke))


def execute(all_steps: list[Step]) -> None:
    """Run every step not yet done (in order), making the local products of its dependencies available first."""
    (DATA / "steps").mkdir(parents=True, exist_ok=True)
    by_name = {s.name: s for s in all_steps}
    state: dict[str, str] = {}  # name -> "ok" | "failed" | "skipped"

    def ensure(name: str, stack: tuple = ()) -> bool:
        """The step is done and its local products are on this machine (fetched or re-made)."""
        st = by_name[name]
        if state.get(name) in ("failed", "skipped"):
            return False
        if state.get(name) == "ok" and all(p.exists() for p in st.local):
            return True
        done = state.get(name) == "ok" or bucket_has(f"steps/{name}.ok")
        if done and all(p.exists() for p in st.local):
            state[name] = "ok"
            return True
        if done and st.fetchable and all(fetch(rel, path) for rel, path in st.fetchable.items()) and all(
            p.exists() for p in st.local
        ):
            state[name] = "ok"
            return True
        if not all(ensure(d, (*stack, name)) for d in st.deps):
            state[name] = "skipped"
            write_json(DATA / "steps" / f"{name}.json", {"status": "skipped (a dependency failed)", "start": time.time(),
                                                          "end": time.time()})
            return False
        log("step", name=name, rerun=done)
        rc = run(st)
        state[name] = "ok" if rc == 0 else "failed"
        if rc == 0:
            mark_ok(name)
        publish()
        return rc == 0

    for st in all_steps:
        if st.name not in state:
            ensure(st.name)
    publish()
    log("pipeline end", state=state)


if __name__ == "__main__":
    main()
