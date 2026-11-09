"""Live prompts against a deployed v2 stack (CP3, P52 part 2): real Sonnet and Haiku, judged by the v2 rules.

    uv run python -u scripts/live_prompts.py https://dev.earthgrep.com --ipv4 [--email e2e@earthgrep.local] \
        [--only NAME ...] [--max-usd 15] [--out live.json]

The password comes from the macOS Keychain (--keychain, default service `earthgrep-dev-e2e`) or $EG_PASSWORD; it is
never printed.
Prompts run as chats: a follow-up reuses its chat (conversation id) and clicks the chat's active search. Each prompt
reports pass/fail against the spec (earthgrep_agents.v2.evals.rules plus the prompt's own checks), time, cost (the
job's ledger cost) and the trace of tool calls. Stops before a prompt when --max-usd is spent.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from earthgrep.agent_schemas import FinalKind
from earthgrep_agents.v2.evals.rules import Expect, check_chat, check_events

sys.path.insert(0, os.path.dirname(__file__))
from e2e_v2 import Client

Check = Callable[[dict[str, Any], list[str]], list[str]]


def _tools(job: dict[str, Any]) -> list[str]:
    out = []
    for e in job["events"]:
        if e["type"] == "tool_start":
            d = e["data"]
            extra = d.get("input", {}).get("type") or d.get("input", {}).get("filter") or ""
            out.append(d["tool"] + (f":{extra}" if extra else ""))
    return out


def _final(job: dict[str, Any]) -> dict[str, Any]:
    return next((e["data"] for e in job["events"] if e["type"] == "final"), {})


def feedback_first(job: dict[str, Any], tools: list[str]) -> list[str]:
    change = [i for i, t in enumerate(tools) if t.split(":")[0] in ("search", "check", "find_examples", "set_scope")]
    fb = [i for i, t in enumerate(tools) if t == "find_feedback"]
    if not fb:
        return ["follow-up without find_feedback"]
    return ["changed the search before find_feedback"] if change and change[0] < fb[0] else []


def says(*words: str) -> Check:
    return lambda job, tools: [
        f"final text lacks {w!r}" for w in words if w.lower() not in _final(job).get("text", "").lower()
    ]


def uses(*names: str) -> Check:
    return lambda job, tools: [f"no {n} call" for n in names if not any(t.startswith(n) for t in tools)]


def searches(n: int, opened: bool) -> Check:
    """After the message the chat has n searches, and this message opened a new one (or not)."""

    def check(job: dict[str, Any], tools: list[str]) -> list[str]:
        ev = [e["data"] for e in job["events"] if e["type"] == "searches"]
        if not ev:
            return ["no searches event"]
        bad = [f"{len(ev[-1]['searches'])} searches, want {n}"] if len(ev[-1]["searches"]) != n else []
        if any(d.get("opened") for d in ev) != opened:
            bad.append("opened a new search" if not opened else "did not open a new search")
        return bad

    return check


def lr_under(seconds: float) -> Check:
    def check(job: dict[str, Any], tools: list[str]) -> list[str]:
        ends = [e["data"] for e in job["events"] if e["type"] == "tool_end" and e["data"]["tool"] == "search"]
        slow = [x["ms"] / 1000 for x in ends if (x.get("ms") or 0) > seconds * 1000]
        return [f"a search took {s:.0f} s > {seconds:.0f} s" for s in slow]

    return check


@dataclass
class Prompt:
    name: str
    chat: str  # prompts with the same chat run in one conversation, in order
    text: str
    expect: Expect
    checks: tuple[Check, ...] = ()
    click: bool = True  # send the chat's active search as options.search_id (the app's click); False: routing alone
    result: dict[str, Any] = field(default_factory=dict)


R = FinalKind.results
PROMPTS = [
    Prompt("new_search", "A", "golf courses in Massachusetts", Expect(kind=R, shown_min=1),
           (uses("set_scope", "search"),)),
    Prompt("follow_up_lr", "A", "half of these are just parks, refine it", Expect(kind=R),
           (feedback_first, uses("search:refine"), lr_under(45))),
    Prompt("try_again", "A", "try again", Expect(kind=R), (feedback_first,)),
    Prompt("show_all", "A", "show me all of them", Expect(kind=R), (feedback_first, uses("show:all"))),
    Prompt("make_file", "A", "write a PDF report on the initial findings", Expect(round_types=(), files_min=1),
           (uses("make_file"),)),  # the rules catch a file name make_file did not write
    Prompt("polygon_county", "B", "golf courses in Middlesex County, Massachusetts", Expect(kind=R, polygon=True),
           (uses("set_polygon"),)),
    Prompt("polygon_theme", "C", "campgrounds inside US national parks", Expect(kind=R, polygon=True),
           (uses("set_polygon"),)),
    Prompt("cant_answer", "D", "solar farms in Kenya", Expect(kind=FinalKind.cant_answer, round_types=())),
    Prompt("other_year", "E", "solar farms in Rhode Island in 2019", Expect(kind=R), (says("2025"),)),
    Prompt("ambiguous", "F", "parks in Georgia", Expect(kind=FinalKind.question, round_types=())),
    # routing without a click (rules 3, 4, 5): follow-ups carry no search_id
    Prompt("route_base", "H", "golf courses in Rhode Island", Expect(kind=R), (searches(1, True),)),
    Prompt("route_follow_up", "H", "refine it", Expect(kind=R), (feedback_first, uses("search:refine"),
           searches(1, False)), click=False),
    Prompt("route_new_search", "H", "now solar farms in Vermont", Expect(kind=R), (searches(2, True),), click=False),
    Prompt("route_unclear", "H", "what about the other ones?", Expect(kind=FinalKind.question, round_types=()),
           (searches(2, False),), click=False),
    Prompt("big_scope_lr", "G", "airports in Texas, refine with logistic regression after the check", Expect(kind=R),
           (uses("search:refine"), lr_under(45))),
]  # fmt: skip


API_DOWN_S = 600.0  # give a job up after this long without one usable answer from GET /jobs/{id}


def password(service: str) -> str:
    if os.environ.get("EG_PASSWORD"):
        return os.environ["EG_PASSWORD"]
    cmd = ["security", "find-generic-password", "-s", service, "-w"]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def run_prompt(c: Client, p: Prompt, chat_id: str, search_id: str | None, timeout: float) -> dict[str, Any]:
    t0 = time.monotonic()
    body: dict[str, Any] = {"text": p.text, "conversation_id": chat_id, "client_msg_id": str(uuid.uuid4())}
    if search_id:
        body["options"] = {"search_id": search_id}
    code, job = c("POST", "/jobs", body)
    if code != 202:
        return {"failures": [f"create job: {code} {job}"]}
    after, events, j = 0, [], {"status": "queued"}
    down_since: float | None = None  # first failed poll of the current API outage
    while j["status"] not in ("done", "failed", "cancelled"):
        if time.monotonic() - t0 > timeout:
            return {"job_id": job["job_id"], "failures": [f"timeout after {timeout:.0f} s"], "events": events}
        time.sleep(1.5)
        try:
            code, got = c("GET", f"/jobs/{job['job_id']}?after={after}")
        except (OSError, ValueError) as e:  # connection refused, read timeout, non-JSON body
            code, got = 0, {"error": str(e)[:200]}
        if code != 200 or "status" not in got:  # the API is hurting (Redis restarting, ...): wait, never crash
            down_since = down_since or time.monotonic()
            if time.monotonic() - down_since > API_DOWN_S:
                fail = f"API unavailable for {API_DOWN_S:.0f} s: {code} {str(got)[:200]}"
                return {"job_id": job["job_id"], "failures": [fail], "events": events}
            continue
        down_since, j = None, got
        events += j["events"]
        after = j["last_seq"]
    return j | {"events": events, "seconds": round(time.monotonic() - t0, 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--email", default="e2e@earthgrep.local")
    ap.add_argument("--keychain", default="earthgrep-dev-e2e", help="Keychain service holding the password")
    ap.add_argument("--ipv4", action="store_true")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--max-usd", type=float, default=15)
    ap.add_argument("--timeout", type=float, default=1260)
    ap.add_argument("--out")
    a = ap.parse_args()
    if a.ipv4:
        import socket

        orig = socket.getaddrinfo
        socket.getaddrinfo = lambda host, port, family=0, *args, **kw: orig(host, port, socket.AF_INET, *args, **kw)  # ty: ignore[invalid-assignment]
    c = Client(a.base)
    session = c.login(a.email, password(a.keychain))
    print("features:", session.get("features"))
    chats: dict[str, str] = {}
    spent, rows = 0.0, []
    for p in PROMPTS:
        if a.only and p.name not in a.only:
            continue
        if spent >= a.max_usd:
            print(f"stop: ${spent:.2f} spent")
            break
        chat_id = chats.setdefault(p.chat, str(uuid.uuid4()))
        code, detail = c("GET", f"/chats/{chat_id}")
        active = detail.get("chat", {}).get("active_search_id") if code == 200 and p.click else None
        job = run_prompt(c, p, chat_id, active, a.timeout)
        tools = _tools(job) if "events" in job else []
        fails = list(job.get("failures", []))
        if "status" in job:
            fails += check_events(job, p.expect)
            code, detail = c("GET", f"/chats/{chat_id}")
            fails += check_chat(detail, job) if code == 200 else [f"GET /chats {code}"]
            for chk in p.checks:
                fails += chk(job, tools)
        cost = float(job.get("cost_usd") or 0)
        spent += cost
        final = _final(job)
        row = {"name": p.name, "text": p.text, "job_id": job.get("job_id"), "pass": not fails, "failures": fails,
               "seconds": job.get("seconds"), "cost_usd": cost, "kind": final.get("kind"), "tools": tools,
               "final": final.get("text", "")[:600]}  # fmt: skip
        rows.append(row)
        print(
            f"{'PASS' if not fails else 'FAIL'} {p.name:<15} {row['seconds']} s ${cost:.3f} {final.get('kind')} {tools}"
        )
        for f in fails:
            print(f"     - {f}")
        print(f"     final: {row['final'][:300]}")
    print(f"total ${spent:.2f}, {sum(r['pass'] for r in rows)}/{len(rows)} pass")
    if a.out:
        with open(a.out, "w") as f:
            json.dump(rows, f, indent=1)
    return 0 if all(r["pass"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
