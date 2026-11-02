"""Agent benchmark against a deployed v2 stack (an agent lab such as luka.earthgrep.com, or dev): the live prompt set
of scripts/live_prompts.py, judged by the v2 rules, with every run kept in its own directory so runs can be compared.

    uv run python -u scripts/bench.py run https://luka.earthgrep.com --email you@example.com [--only NAME ...] \
        [--repeat 3] [--max-usd 10] [--label prompts-v3] [--dir bench-runs]
    uv run python scripts/bench.py compare bench-runs/<run A> bench-runs/<run B>

The password comes from $EG_PASSWORD or the macOS Keychain (--keychain); it is never printed. A run directory
`<Boston time>-<build>[-label]` holds run.json (target, build from /api/v1/health, label, prompt set, totals) and
results.jsonl (one row per prompt and repeat: pass, failures, seconds, cost, kind, tools, final text, the job events).
The agent is not deterministic, so --repeat runs each prompt (each chat) several times; compare shows the pass rate,
median time and median cost per prompt side by side. Keep runs on S3: the lab VM may write
s3://earthgrep-data-094028239533-usw2/lab/<name>/bench/ (aws s3 sync bench-runs/ <that>).

This is the scaffold; the scoring is meant to grow (result quality against OSM, more prompts): add prompts and checks
in scripts/live_prompts.py PROMPTS, or pass another module with --prompts.
"""

import argparse
import importlib
import json
import os
import statistics
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
import live_prompts as lp
from e2e_v2 import Client

from earthgrep_agents.v2.evals.rules import check_chat, check_events

BOSTON = ZoneInfo("America/New_York")


def run_set(c: Client, prompts: list[lp.Prompt], repeat: int, max_usd: float, timeout: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    spent = 0.0
    for r in range(repeat):
        chats: dict[str, str] = {}  # a new conversation per repeat
        for p in prompts:
            if spent >= max_usd:
                print(f"stop: ${spent:.2f} spent (--max-usd {max_usd})")
                return rows
            chat_id = chats.setdefault(p.chat, str(uuid.uuid4()))
            code, detail = c("GET", f"/chats/{chat_id}")
            active = detail.get("chat", {}).get("active_search_id") if code == 200 and p.click else None
            job = lp.run_prompt(c, p, chat_id, active, timeout)
            tools = lp._tools(job) if "events" in job else []
            fails = list(job.get("failures", []))
            if "status" in job:
                fails += check_events(job, p.expect)
                code, detail = c("GET", f"/chats/{chat_id}")
                fails += check_chat(detail, job) if code == 200 else [f"GET /chats {code}"]
                for chk in p.checks:
                    fails += chk(job, tools)
            cost = float(job.get("cost_usd") or 0)
            spent += cost
            final = lp._final(job)
            row = {"name": p.name, "repeat": r, "text": p.text, "job_id": job.get("job_id"), "pass": not fails,
                   "failures": fails, "seconds": job.get("seconds"), "cost_usd": cost, "kind": final.get("kind"),
                   "tools": tools, "final": final.get("text", ""), "events": job.get("events", [])}  # fmt: skip
            rows.append(row)
            print(f"{'PASS' if not fails else 'FAIL'} {p.name:<17} #{r} {row['seconds']} s ${cost:.3f} {tools}")
            for f in fails:
                print(f"     - {f}")
    return rows


def cmd_run(a: argparse.Namespace) -> int:
    prompts: list[lp.Prompt] = importlib.import_module(a.prompts).PROMPTS
    if a.only:
        prompts = [p for p in prompts if p.name in a.only]
    c = Client(a.base)
    session = c.login(a.email, lp.password(a.keychain))
    code, health = c("GET", "/health")
    build = str(health.get("version") or "unknown") if code == 200 else "unknown"
    started = datetime.now(BOSTON)
    name = f"{started:%Y%m%d-%H%M}-{build}" + (f"-{a.label}" if a.label else "")
    out = Path(a.dir) / name
    out.mkdir(parents=True, exist_ok=False)
    t0 = time.monotonic()
    rows = run_set(c, prompts, a.repeat, a.max_usd, a.timeout)
    with (out / "results.jsonl").open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    meta = {"target": a.base, "build": build, "label": a.label, "started": started.isoformat(),
            "minutes": round((time.monotonic() - t0) / 60, 1), "features": session.get("features"),
            "prompts": [p.name for p in prompts], "repeat": a.repeat, "runs": len(rows),
            "passed": sum(r["pass"] for r in rows), "cost_usd": round(sum(r["cost_usd"] for r in rows), 4)}  # fmt: skip
    (out / "run.json").write_text(json.dumps(meta, indent=1))
    print(f"{meta['passed']}/{meta['runs']} pass, ${meta['cost_usd']:.2f}, {meta['minutes']} min -> {out}")
    return 0 if meta["passed"] == meta["runs"] else 1


def _per_prompt(run: Path) -> dict[str, dict[str, float]]:
    rows = [json.loads(line) for line in (run / "results.jsonl").read_text().splitlines() if line.strip()]
    out: dict[str, dict[str, float]] = {}
    for name in dict.fromkeys(r["name"] for r in rows):
        mine = [r for r in rows if r["name"] == name]
        out[name] = {
            "pass": sum(r["pass"] for r in mine) / len(mine),
            "s": statistics.median(r["seconds"] or 0 for r in mine),
            "usd": statistics.median(r["cost_usd"] for r in mine),
        }
    return out


def cmd_compare(a: argparse.Namespace) -> int:
    runs = [Path(a.a), Path(a.b)]
    left, right = (_per_prompt(r) for r in runs)
    print(f"A = {runs[0].name}\nB = {runs[1].name}\n")
    print(f"{'prompt':<18} {'pass A':>6} {'pass B':>6} {'s A':>6} {'s B':>6} {'$ A':>6} {'$ B':>6}")
    for name in dict.fromkeys([*left, *right]):
        x, y = left.get(name), right.get(name)
        if not (x and y):
            print(f"{name:<18} only in {'A' if x else 'B'}")
            continue
        cols = f"{x['pass']:>6.0%} {y['pass']:>6.0%} {x['s']:>6.0f} {y['s']:>6.0f}"
        print(f"{name:<18} {cols} {x['usd']:>6.3f} {y['usd']:>6.3f}")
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
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    a = ap.parse_args()
    return cmd_run(a) if a.cmd == "run" else cmd_compare(a)


if __name__ == "__main__":
    sys.exit(main())
