"""One v2 agent message through the public API, then the rule checks on its events, chat rows and ledger rows (P40b).

    uv run python scripts/e2e_v2.py BASE_URL [--text T] [--expect cp2|results|cant_answer|question] [--psql CMD]

Logs in like scripts/e2e_query.py (first admin on a fresh laptop stack), sends one message (POST /jobs; the
conversation id is the chat id), polls GET /jobs/{id} to the end, reads GET /chats/{chat_id}, and runs
earthgrep_agents.v2.evals.rules on all of it. With --psql (a command that runs one SQL string and prints the result,
e.g. `docker compose ... exec -T postgres psql -U earthgrep -d earthgrep -tA -c`) it also checks the job's llm_calls
rows. Exits 1 and lists every failed rule. Passwords are never printed.
"""

import argparse
import http.cookiejar
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

from earthgrep.agent_schemas import FinalKind, Tier
from earthgrep_agents.v2.evals.rules import Expect, check_chat, check_events, check_ledger

H = {"X-Earthgrep-Client": "web/1", "Content-Type": "application/json", "User-Agent": "earthgrep-e2e/1"}
# CP2: one full message with the scripted model: polygon scope, examples, search, check, one LR refine, show, final.
CP2_TEXT = "golf courses in Middlesex County, Massachusetts"
EXPECT = {
    "cp2": Expect(
        kind=FinalKind.results,
        tools=("set_scope", "set_polygon", "find_examples", "search", "check", "search", "check", "show"),
        round_types=("initial", "refine"),
        polygon=True,
        shown_min=1,
        tiers=frozenset({Tier.sure_yes, Tier.likely_no}),
    ),
    "results": Expect(kind=FinalKind.results, shown_min=1),
    "cant_answer": Expect(kind=FinalKind.cant_answer),
    "question": Expect(kind=FinalKind.question),
}


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/") + "/api/v1"
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=H, method=method)
        try:
            with self.op.open(req, timeout=60) as r:
                raw = r.read()
                return r.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def login(self, email: str, password: str) -> dict[str, Any]:
        if self("GET", "/session")[1].get("setup_required"):
            setup = {"setup_password": os.environ.get("EG_SETUP_PASSWORD", "dev"), "email": email, "name": "Dev"}
            code, _ = self("POST", "/session/setup", setup | {"password": password})
            assert code == 204, f"first admin setup failed: {code}"
        code, _ = self("POST", "/session", {"email": email, "password": password})
        assert code == 204, f"login failed: {code}"
        return self("GET", "/session")[1]


def run_message(c: Client, text: str, chat_id: str, timeout: float) -> dict[str, Any]:
    t0 = time.monotonic()
    code, job = c("POST", "/jobs", {"text": text, "conversation_id": chat_id, "client_msg_id": str(uuid.uuid4())})
    assert code == 202, f"create job: {code} {job}"
    after, events, j = 0, [], {"status": "queued"}
    while j["status"] not in ("done", "failed", "cancelled"):
        if time.monotonic() - t0 > timeout:
            sys.exit(f"timeout after {timeout} s (status {j['status']})")
        time.sleep(0.5)
        code, j = c("GET", f"/jobs/{job['job_id']}?after={after}")
        assert code == 200, f"poll: {code} {j}"
        for e in j["events"]:
            if e["type"] != "thinking":
                print(f"{time.monotonic() - t0:7.1f}s #{e['seq']:<4} {e['type']:<12} {json.dumps(e['data'])[:140]}")
        events += j["events"]
        after = j["last_seq"]
    print(f"status {j['status']} after {time.monotonic() - t0:.1f} s, cost {j.get('cost_usd')}")
    return j | {"events": events}


def ledger_rows(psql: str, job_id: str) -> list[dict[str, Any]]:
    sql = (
        "SELECT coalesce(json_agg(json_build_object('anthropic_id', anthropic_id, 'user_id', user_id, "
        f"'purpose', purpose, 'usd', usd)), '[]') FROM llm_calls WHERE job_id = '{job_id}'"
    )
    out = subprocess.run([*shlex.split(psql), sql], capture_output=True, text=True, check=True).stdout
    return json.loads(out.strip() or "[]")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--text", default=CP2_TEXT)
    ap.add_argument("--expect", choices=sorted(EXPECT), default="cp2")
    ap.add_argument("--email", default=os.environ.get("EG_EMAIL", "dev@earthgrep.local"))
    ap.add_argument("--psql", help="command that runs one SQL string against the app database")
    ap.add_argument("--out", help="write the finished job (all events) here as JSON")
    ap.add_argument("--timeout", type=float, default=300)
    a = ap.parse_args()
    c = Client(a.base)
    session = c.login(a.email, os.environ.get("EG_PASSWORD", "dev-laptop-only"))
    user_id = str((session.get("user") or {}).get("id", ""))
    features = session.get("features") or {}
    print("features:", features)
    if features.get("harness") != "v2":
        sys.exit("this deployment does not run the v2 agent (/session features.harness != v2)")
    if a.expect == "cp2" and not (features.get("polygons") and features.get("lr")):
        sys.exit("cp2 needs AGENT_POLYGONS=1 and AGENT_LR=1 on the worker")
    chat_id = str(uuid.uuid4())
    job = run_message(c, a.text, chat_id, a.timeout)
    if a.out:
        with open(a.out, "w") as f:
            json.dump(job, f)
    failures = [f"events: {b}" for b in check_events(job, EXPECT[a.expect])]
    code, detail = c("GET", f"/chats/{chat_id}")
    if code != 200:
        failures.append(f"chat: GET /chats/{chat_id} answered {code}")
    else:
        failures += [f"chat: {b}" for b in check_chat(detail, job)]
    if a.psql:
        rows = ledger_rows(a.psql, job["job_id"])
        print(f"llm_calls: {len(rows)} rows, ${sum(float(r['usd']) for r in rows):.4f}")
        failures += [f"ledger: {b}" for b in check_ledger(rows, user_id=user_id, cost_usd=job.get("cost_usd"))]
    if failures:
        print("\n".join(["FAILED rules:", *failures]))
        sys.exit(1)
    print(f"e2e v2 passed ({a.expect})")


if __name__ == "__main__":
    main()
