"""Agent benchmark against a deployed v2 stack (an agent lab such as luka.earthgrep.com, or dev): the live prompt set
of scripts/live_prompts.py, judged by the v2 rules, with every run kept in its own directory so runs can be compared.

    uv run python -u scripts/bench.py run https://luka.earthgrep.com --email you@example.com [--only NAME ...] \
        [--repeat 3] [--max-usd 10] [--label prompts-v3] [--dir bench-runs]
    uv run python scripts/bench.py compare bench-runs/<run A> bench-runs/<run B>

The password comes from $EG_PASSWORD or the macOS Keychain (--keychain); it is never printed. A run directory
`<Boston time>-<build>[-label]` holds run.json (target, build from /api/v1/health, label, prompt set, totals) and
results.jsonl (one row per prompt and repeat: pass, failures, seconds, cost, kind, tools, final text, the job events).
run.json is written before the first prompt and results.jsonl is appended as each prompt finishes, so a run that dies
(API outage, closed laptop) is continued with `run --resume <run dir>`: same base and email, the prompts and repeat
come from run.json, finished rows are skipped and a live W&B run is resumed.
The agent is not deterministic, so --repeat runs each prompt (each chat) several times; compare shows the pass rate,
median time and median cost per prompt side by side. Keep runs on S3: the lab VM may write
s3://earthgrep-data-094028239533-usw2/lab/<name>/bench/ (aws s3 sync bench-runs/ <that>).

Result quality (D35): a prompt module may also export TRUTH (prompt name -> TruthSpec) and CORE (the cheap subset,
--core); scripts/bench_queries.py does. Each such row then carries precision of the shown places and recall against
the held-out OSM truth in --truth-dir (earthgrep_agents.v2.evals.quality), run.json the per-query aggregate, the truth
version (manifest sha) and the local checkout's prompt version. `truth` builds the truth files from PostGIS
(EARTHGREP_OSM_DSN; the lab VM reaches it), `spend` sums the cost of every run in --dir against the budget, and
--wandb opens a live W&B run before the first prompt and logs each prompt as it finishes (scripts/bench_wandb.py
also uploads a finished run directory on its own). Every run and what it decided is logged in
docs/agent/experiment-log.md.
"""

import argparse
import importlib
import json
import os
import re
import statistics
import sys
import time
import uuid
from collections.abc import Callable, Collection, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import bench_wandb as bw
import live_prompts as lp
from e2e_v2 import Client

from earthgrep_agents.v2.evals import quality as qm
from earthgrep_agents.v2.evals.rules import check_chat, check_events
from earthgrep_agents.v2.prompting import prompt_version

BOSTON = ZoneInfo("America/New_York")
Truth = dict[str, tuple[qm.TruthSpec, list[dict[str, Any]]]]  # prompt name -> (spec, truth features)


class Tracker:
    """A live W&B run: opened before the first prompt, one point per finished prompt (its scores, cost and time plus
    the running totals), and at the end the summary, the per-prompt table and the run files."""

    def __init__(self, project: str, entity: str | None, name: str, config: dict[str, Any], out: Path,
                 rows: Sequence[dict[str, Any]] = (), run_id: str | None = None) -> None:  # fmt: skip
        import wandb

        self.run = wandb.init(project=project, entity=entity, name=name, config=config, dir=str(out), id=run_id,
                              resume="must" if run_id else None)  # fmt: skip
        self.rows: list[dict[str, Any]] = list(rows)  # a resumed run continues the running totals
        print(f"W&B: {self.run.url}")

    def row(self, row: dict[str, Any]) -> None:
        self.rows.append(row)
        agg = qm.aggregate(self.rows)
        point = {
            k: (int(row[k]) if isinstance(row[k], bool) else row[k]) for k in bw.LIVE_KEYS if row.get(k) is not None
        }
        point |= {"prompt": f"{row['name']} #{row['repeat']}", "done": len(self.rows),
                  "spent_usd": round(sum(r["cost_usd"] for r in self.rows), 4),
                  "pass_rate": sum(r["pass"] for r in self.rows) / len(self.rows),
                  "macro_precision": agg["macro_precision"], "macro_recall": agg["macro_recall"],
                  "macro_recall_ceiling": agg["macro_recall_ceiling"]}  # fmt: skip
        self.run.log({k: v for k, v in point.items() if v is not None})

    def finish(self, meta: dict[str, Any], out: Path) -> str:
        bw.fill(self.run, meta, self.rows, out)
        url = str(self.run.url)
        self.run.finish()
        return url


def run_set(
    c: Client,
    prompts: list[lp.Prompt],
    repeat: int,
    max_usd: float,
    timeout: float,
    truth: Truth | None = None,
    on_row: Callable[[dict[str, Any]], None] | None = None,
    done: Collection[tuple[str, int]] = frozenset(),
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    spent = 0.0
    failed_in_a_row = 0
    for r in range(repeat):
        chats: dict[str, str] = {}  # a new conversation per repeat
        for p in prompts:
            if (p.name, r) in done:  # --resume: already in results.jsonl
                continue
            if spent >= max_usd:
                print(f"stop: ${spent:.2f} spent (--max-usd {max_usd})")
                return rows
            chat_id = chats.setdefault(p.chat, str(uuid.uuid4()))
            code, detail = c("GET", f"/chats/{chat_id}")
            active = detail.get("chat", {}).get("active_search_id") if code == 200 and p.click else None
            job = lp.run_prompt(c, p, chat_id, active, timeout)
            if (wait := _retry_after(job)) is not None:  # the API's jobs-per-hour limit: wait it out, once
                print(f"rate limited: waiting {wait} s before {p.name}")
                time.sleep(min(wait, 3600) + 1)
                job = lp.run_prompt(c, p, chat_id, active, timeout)
            failed_in_a_row = 0 if job.get("status") in ("done", "cancelled") else failed_in_a_row + 1  # or API down
            tools = lp._tools(job) if "events" in job else []
            fails = list(job.get("failures", []))
            quality: dict[str, Any] = {}
            counts: dict[str, Any] = {}
            if "status" in job:
                fails += check_events(job, p.expect)
                code, detail = c("GET", f"/chats/{chat_id}")
                fails += check_chat(detail, job) if code == 200 else [f"GET /chats {code}"]
                for chk in p.checks:
                    fails += chk(job, tools)
                if truth and p.name in truth:
                    spec, features = truth[p.name]
                    places = [pl for s in (detail.get("searches") or []) for pl in s.get("places") or []]
                    quality = qm.score(job["events"], features, spec, places if code == 200 else ()).row()
                else:  # no truth (bench_anthony, live_prompts): how much was shown and how much of it Haiku called yes
                    shown = qm.shown_places(job["events"])[0]
                    counts = {"shown": len(shown), "yes_shown": sum(qm._yes(pl) for pl in shown)}
            cost = float(job.get("cost_usd") or 0)
            spent += cost
            final = lp._final(job) if "events" in job else {}  # no events: the job was never created
            row = {"name": p.name, "repeat": r, "text": p.text, "job_id": job.get("job_id"), "pass": not fails,
                   "failures": fails, "seconds": job.get("seconds"), "cost_usd": cost, "kind": final.get("kind"),
                   "tools": tools, "final": final.get("text", ""), "events": job.get("events", [])}  # fmt: skip
            row |= quality or counts
            rows.append(row)
            pr = ""
            if quality:  # R x/y: recall / the ceiling k allows (shown / held-out)
                pr = f" P {_pct(quality['precision'])} R {_pct(quality['recall'])}/{_pct(quality['recall_ceiling'])}"
            elif counts:
                pr = f" shown {counts['shown']} yes {counts['yes_shown']}"
            print(f"{'PASS' if not fails else 'FAIL'} {p.name:<17} #{r} {row['seconds']} s ${cost:.3f}{pr} {tools}")
            if on_row:
                on_row(row)
            if failed_in_a_row >= 3:
                print("stop: three jobs in a row failed (the agent or the API key is down)")
                return rows
            for f in fails:
                print(f"     - {f}")
    return rows


def _retry_after(job: dict[str, Any]) -> int | None:
    """Seconds to wait when the job could not be created because of the API's rate limit (429), else None."""
    for f in job.get("failures", []) if "status" not in job else []:
        if f.startswith("create job: 429") and (m := re.search(r"'retry_after_s': (\d+)", f)):
            return int(m.group(1))
    return None


def _pct(x: float | None) -> str:
    return f"{x:.0%}" if x is not None else "  -"


def load_truth(mod: Any, names: list[str], truth_dir: Path) -> tuple[Truth, str | None]:
    """(prompt name -> (spec, features), truth version) for the prompts the module has truth for; a missing file is
    an error (build it with `truth` on the lab VM)."""
    specs: dict[str, qm.TruthSpec] = getattr(mod, "TRUTH", {})
    out: Truth = {}
    for name in names:
        if name in specs:
            path = truth_dir / f"{name}.geojson.gz"
            if not path.exists():
                sys.exit(f"no truth file {path}: run `bench.py truth --prompts {mod.__name__}` on the lab VM")
            out[name] = (specs[name], qm.load_truth(path))
    manifest = truth_dir / "manifest.json"
    return out, qm.truth_version(manifest) if out and manifest.exists() else None


def _rows(run: Path) -> list[dict[str, Any]]:
    path = run / "results.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def cmd_run(a: argparse.Namespace) -> int:
    resume = Path(a.resume) if a.resume else None
    meta: dict[str, Any] = json.loads((resume / "run.json").read_text()) if resume else {}
    if resume:  # same prompts and repeat as the run being continued
        a.prompts, a.only, a.repeat, a.core = meta["prompts_module"], meta["prompts"], meta["repeat"], False
    mod = importlib.import_module(a.prompts)
    prompts: list[lp.Prompt] = mod.PROMPTS
    if a.core:
        prompts = [p for p in prompts if p.name in getattr(mod, "CORE", frozenset())]
    if a.only:
        prompts = [p for p in prompts if p.name in a.only]
    truth, truth_ver = load_truth(mod, [p.name for p in prompts], Path(a.truth_dir))
    c = Client(a.base)
    session = c.login(a.email, lp.password(a.keychain))
    code, health = c("GET", "/health")
    build = str(health.get("version") or "unknown") if code == 200 else "unknown"
    if resume:
        out, prior = resume, _rows(resume)
        newer = f" (build now {build}, was {meta['build']})" if build != meta["build"] else ""
        print(f"resuming {out.name}: {len(prior)} rows done{newer}")
    else:
        started = datetime.now(BOSTON)
        out = Path(a.dir) / (f"{started:%Y%m%d-%H%M}-{build}" + (f"-{a.label}" if a.label else ""))
        out.mkdir(parents=True, exist_ok=False)
        meta = {"target": a.base, "build": build, "label": a.label, "started": started.isoformat(),
                "features": session.get("features"), "prompts_module": a.prompts,
                "prompts": [p.name for p in prompts], "repeat": a.repeat, "truth_version": truth_ver,
                "prompt_version_local": prompt_version()}  # fmt: skip
        prior = []
    tracker = None
    if a.wandb:
        tracker = Tracker(
            a.wandb_project, a.wandb_entity, out.name, bw.config_of(meta), out, prior, meta.get("wandb_id")
        )
        meta["wandb_id"] = tracker.run.id
    (out / "run.json").write_text(json.dumps(meta, indent=1))  # before the first prompt: a dead run can be resumed
    done = {(r["name"], r["repeat"]) for r in prior}
    t0 = time.monotonic()
    with (out / "results.jsonl").open("a") as f:

        def on_row(row: dict[str, Any]) -> None:  # on disk the moment the prompt is finished
            f.write(json.dumps(row) + "\n")
            f.flush()
            if tracker:
                tracker.row(row)

        rows = prior + run_set(c, prompts, a.repeat, a.max_usd, a.timeout, truth, on_row, done)
    quality = qm.aggregate(rows)
    meta |= {"minutes": round(meta.get("minutes", 0) + (time.monotonic() - t0) / 60, 1), "runs": len(rows),
             "passed": sum(r["pass"] for r in rows), "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
             "quality": quality}  # fmt: skip
    (out / "run.json").write_text(json.dumps(meta, indent=1))
    if tracker:
        meta["wandb_url"] = tracker.finish(meta, out)
        (out / "run.json").write_text(json.dumps(meta, indent=1))
    p_, r_, rc = (quality.get(k) for k in ("macro_precision", "macro_recall", "macro_recall_ceiling"))
    pr = f", P {_pct(p_)} R {_pct(r_)}/{_pct(rc)}" if truth else ""
    print(f"{meta['passed']}/{meta['runs']} pass{pr}, ${meta['cost_usd']:.2f}, {meta['minutes']} min -> {out}")
    return 0 if meta["passed"] == meta["runs"] else 1


def cmd_truth(a: argparse.Namespace) -> int:
    from earthgrep_agents.v2.evals.truth_osm import fetch_truth, import_date

    dsn = os.environ.get("EARTHGREP_OSM_DSN")
    if not dsn:
        sys.exit("set EARTHGREP_OSM_DSN (postgresql://osm_reader:...@<data box>:5433/osm); only the lab VM reaches it")
    specs: dict[str, qm.TruthSpec] = importlib.import_module(a.prompts).TRUTH
    out = Path(a.truth_dir)
    manifest_path = out / "manifest.json"
    manifest: dict[str, Any] = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    for name, spec in specs.items():
        if a.only and name not in a.only:
            continue
        t0 = time.monotonic()
        features = fetch_truth(dsn, spec)
        sha = qm.write_truth(out / f"{name}.geojson.gz", features)
        small = sum(bool(f["properties"]["small"]) for f in features)
        manifest[name] = {"region": spec.region, "tags": list(spec.tags), "min_area_m2": spec.min_area_m2,
                          "match_m": spec.match_m, "count": len(features), "small": small, "sha256": sha,
                          "osm_import": import_date(dsn), "built": datetime.now(BOSTON).isoformat()}  # fmt: skip
        print(f"{name:<16} {len(features):>6} features ({small} small) {time.monotonic() - t0:5.1f} s")
    manifest_path.write_text(json.dumps(dict(sorted(manifest.items())), indent=1, sort_keys=True) + "\n")
    print(f"truth version {qm.truth_version(manifest_path)} -> {manifest_path}")
    return 0


def cmd_spend(a: argparse.Namespace) -> int:
    total = 0.0
    for run in sorted(Path(a.dir).glob("*/run.json")):
        meta = json.loads(run.read_text())
        total += float(meta.get("cost_usd") or 0)
        print(f"{run.parent.name:<50} {meta.get('runs', 0):>3} runs ${float(meta.get('cost_usd') or 0):6.2f}")
    print(f"total ${total:.2f} of ${a.budget:.0f} ({total / a.budget:.0%}), ${a.budget - total:.2f} left")
    return 0


def _per_prompt(run: Path) -> dict[str, dict[str, float]]:
    rows = _rows(run)
    out: dict[str, dict[str, float]] = {}
    for name in dict.fromkeys(r["name"] for r in rows):
        mine = [r for r in rows if r["name"] == name]
        out[name] = {
            "pass": sum(r["pass"] for r in mine) / len(mine),
            "s": statistics.median(r["seconds"] or 0 for r in mine),
            "usd": statistics.median(r["cost_usd"] for r in mine),
        }
        for m in ("precision", "recall", "recall_ceiling"):
            vals = [float(r[m]) for r in mine if r.get(m) is not None]
            out[name][m] = statistics.fmean(vals) if vals else float("nan")
            out[name][m + "_range"] = (max(vals) - min(vals)) if vals else 0.0
    return out


def _delta(x: dict[str, float], y: dict[str, float], m: str) -> str:
    """'A -> B' for a quality metric, with '~' when the change is within the repeats' spread of either run."""
    a, b = x[m], y[m]
    if a != a or b != b:  # nan: no quality for this prompt in one of the runs
        return f"{'-' if a != a else f'{a:.0%}':>4} {'-' if b != b else f'{b:.0%}':>5}"
    noise = abs(b - a) <= max(x[m + "_range"], y[m + "_range"])
    return f"{a:>4.0%} {b:>4.0%}{'~' if noise else ' '}"


def cmd_compare(a: argparse.Namespace) -> int:
    runs = [Path(a.a), Path(a.b)]
    left, right = (_per_prompt(r) for r in runs)
    print(f"A = {runs[0].name}\nB = {runs[1].name}\n")
    print(
        f"{'prompt':<18} {'pass A':>6} {'pass B':>6} {'s A':>6} {'s B':>6} {'$ A':>6} {'$ B':>6}  P A  P B   R A  R B "
        "  Rc A Rc B"
    )
    for name in dict.fromkeys([*left, *right]):
        x, y = left.get(name), right.get(name)
        if not (x and y):
            print(f"{name:<18} only in {'A' if x else 'B'}")
            continue
        cols = f"{x['pass']:>6.0%} {y['pass']:>6.0%} {x['s']:>6.0f} {y['s']:>6.0f}"
        print(
            f"{name:<18} {cols} {x['usd']:>6.3f} {y['usd']:>6.3f}  {_delta(x, y, 'precision')} {_delta(x, y, 'recall')}"
            f" {_delta(x, y, 'recall_ceiling')}"
        )
    print("(~ = the change is within the spread of the repeats; Rc = recall ceiling, shown / held-out)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("base")
    r.add_argument("--email", required=True)
    r.add_argument("--keychain", default="earthgrep-lab", help="Keychain service holding the password (macOS)")
    r.add_argument("--prompts", default="live_prompts", help="module (in scripts/) with a PROMPTS list")
    r.add_argument("--only", nargs="*")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--max-usd", type=float, default=10)
    r.add_argument("--timeout", type=float, default=1260)
    r.add_argument("--label", default="")
    r.add_argument("--dir", default="bench-runs")
    r.add_argument("--core", action="store_true", help="only the module's CORE prompts (the cheap subset)")
    r.add_argument("--truth-dir", default=str(Path(__file__).with_name("truth")))
    r.add_argument("--wandb", action="store_true", help="live W&B run: a point per finished prompt, table at the end")
    r.add_argument("--wandb-project", default="earthgrep-bench")
    r.add_argument("--wandb-entity", default=None)
    r.add_argument(
        "--resume", metavar="DIR", help="continue this run directory (its prompts and repeat; done rows skipped)"
    )
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    t = sub.add_parser("truth", help="build the truth files from PostGIS (lab VM)")
    t.add_argument("--prompts", default="bench_queries")
    t.add_argument("--only", nargs="*")
    t.add_argument("--truth-dir", default=str(Path(__file__).with_name("truth")))
    sp = sub.add_parser("spend", help="API spend over every run in --dir")
    sp.add_argument("--dir", default="bench-runs")
    sp.add_argument("--budget", type=float, default=75)
    a = ap.parse_args()
    return {"run": cmd_run, "compare": cmd_compare, "truth": cmd_truth, "spend": cmd_spend}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
