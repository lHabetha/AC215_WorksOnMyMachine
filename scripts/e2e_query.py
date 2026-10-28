"""One query through the public API, as the browser does it (stdlib only). Prints every event; exits 1 on failure.

    python3 scripts/e2e_query.py BASE_URL "query text" [--email E] [--password-env VAR] [--out FILE.jsonl]

Logs in with an account: --email (default $EG_EMAIL, else dev@earthgrep.local) and the password from --password-file
(e.g. ~/.config/earthgrep/app-password, mode 600), else from the environment variable named by --password-env (default
EG_PASSWORD), else "dev-laptop-only". On a stack without accounts (fresh laptop) it first creates that account as the
first admin, unlocked by the setup password $EG_SETUP_PASSWORD (default "dev", the laptop's). Passwords are never
printed."""

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

H = {"X-Earthgrep-Client": "web/1", "Content-Type": "application/json", "User-Agent": "earthgrep-e2e/1"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("text")
    ap.add_argument("--email", default=os.environ.get("EG_EMAIL", "dev@earthgrep.local"))
    ap.add_argument("--password-env", default="EG_PASSWORD")
    ap.add_argument("--password-file")
    ap.add_argument("--out", help="also write every event as JSON lines here")
    ap.add_argument("--timeout", type=float, default=420)
    ap.add_argument("--ipv4", action="store_true", help="resolve IPv4 only (networks where IPv6 is black-holed)")
    a = ap.parse_args()
    if a.ipv4:
        import socket

        orig = socket.getaddrinfo
        socket.getaddrinfo = lambda host, port, family=0, *args, **kw: orig(host, port, socket.AF_INET, *args, **kw)
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            a.base.rstrip("/") + "/api/v1" + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers=H,
            method=method,
        )
        try:
            with op.open(req, timeout=60) as r:
                raw = r.read()
                return r.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    print("health:", call("GET", "/health")[1])
    if a.password_file:
        with open(os.path.expanduser(a.password_file)) as f:
            password = f.read().strip()
    else:
        password = os.environ.get(a.password_env, "dev-laptop-only")
    if call("GET", "/session")[1].get("setup_required"):
        setup = {"setup_password": os.environ.get("EG_SETUP_PASSWORD", "dev"), "email": a.email, "name": "Dev"}
        code, _ = call("POST", "/session/setup", setup | {"password": password})
        assert code == 204, f"first admin setup failed: {code}"
    code, _ = call("POST", "/session", {"email": a.email, "password": password})
    del password
    assert code == 204, f"login failed: {code}"
    t0 = time.monotonic()
    code, job = call(
        "POST", "/jobs", {"text": a.text, "conversation_id": str(uuid.uuid4()), "client_msg_id": str(uuid.uuid4())}
    )
    assert code == 202, f"create job: {code} {job}"
    print("job:", job["job_id"])
    out = open(a.out, "w") if a.out else None  # noqa: SIM115
    after, status = 0, "queued"
    while status not in ("done", "failed"):
        if time.monotonic() - t0 > a.timeout:
            sys.exit(f"timeout after {a.timeout} s (status {status})")
        time.sleep(0.5 if time.monotonic() - t0 < 10 else 2)
        code, j = call("GET", f"/jobs/{job['job_id']}?after={after}")
        assert code == 200, f"poll: {code} {j}"
        for e in j["events"]:
            dt = time.monotonic() - t0
            if out:
                out.write(json.dumps(e | {"t_client_s": round(dt, 2)}) + "\n")
            d = e["data"]
            short = {
                "results": lambda d: f"{len(d['sites']['features'])} sites (replaces {d.get('replaces')})",
                "seeds": lambda d: f"{sum(s['kept'] for s in d['seeds'])} kept of {len(d['seeds'])}",
            }.get(e["type"], lambda d: json.dumps(d)[:200])(d)
            print(f"{dt:7.1f}s #{e['seq']:<3} {e['type']:<8} {short}")
        after, status = j["last_seq"], j["status"]
    print(f"status {status} after {time.monotonic() - t0:.1f} s")
    if status != "done":
        sys.exit(1)
    results = [e for e in j["events"] if e["type"] == "results"]
    final = results[-1]["data"]["sites"]["features"] if results else []
    print(f"final sites: {len(final)}")


if __name__ == "__main__":
    main()
