"""Prove the API serves a real assessor release: start the app in-process (FastAPI TestClient, fake Redis, memory
accounts, no Postgres, no Claude key), log in, and call every assessor endpoint against the release folder.

    uv run python experiments/ma-assessor/check_api.py ~/earthgrep-work/ma-data/release-dev
"""

import sys
import time
from pathlib import Path

import fakeredis
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "api" / "tests"))
from conftest import PASSWORD, seeded_accounts  # noqa: E402

from earthgrep_api.app import create_app  # noqa: E402
from earthgrep_api.settings import ApiSettings  # noqa: E402

H = {"X-Earthgrep-Client": "web/1"}


def main(folder: str) -> None:
    settings = ApiSettings(_env_file=None, session_secret="check", assessor_dir=Path(folder).expanduser())
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None, accounts=seeded_accounts())
    with TestClient(app, base_url="https://testserver") as c:
        r = c.get("/api/v1/assessor/meta")
        print("before login:", r.status_code, r.json()["error"]["code"])
        c.post("/api/v1/session", json={"email": "ada@example.com", "password": PASSWORD}, headers=H)
        t0 = time.monotonic()
        while True:
            r = c.get("/api/v1/assessor/meta")
            if r.status_code != 503 or time.monotonic() - t0 > 120:
                break
            time.sleep(0.5)
        print(f"meta after {time.monotonic() - t0:.1f} s:", r.status_code)
        m = r.json()
        print("  release", m["release"], "| towns", len(m["towns"]), "| kinds", len(m["kinds"]),
              "| villages", sum(len(t["villages"]) for t in m["towns"]))  # fmt: skip
        for q in ["52 bridle path marstons mills", "1090 route 6a w barnstable", "446-U1 Commercial St",
                  "39 seaside ave dennis port", "77 delta"]:  # fmt: skip
            t = time.perf_counter()
            r = c.get("/api/v1/assessor/suggest", params={"q": q})
            items = r.json()["items"]
            print(f"suggest {q!r}: {r.status_code} {(time.perf_counter() - t) * 1000:.1f} ms",
                  [(i["address"], i["village"] or i["town"], i["match"]) for i in items[:3]])  # fmt: skip
        pid = c.get("/api/v1/assessor/suggest", params={"q": "52 bridle path marstons mills"}).json()["items"][0]["id"]
        p = c.get(f"/api/v1/assessor/properties/{pid}").json()
        print("property:", pid, p["address"], p["village"], p["status"], "| lot", round(p["area_lot_sqft"]), "sq ft",
              "| record", {k: p["record"][k] for k in ("fy", "year_built", "total_val", "records")})  # fmt: skip
        at = c.get("/api/v1/assessor/at", params={"lon": p["lon"], "lat": p["lat"]}).json()["items"]
        print("at its point:", [(i["id"], i["address"]) for i in at])
        lst = c.get("/api/v1/assessor/changes", params={"town_id": 20}).json()
        print("changes Barnstable:", lst["total"], "(no results in this release: all not_checked)")
        s = c.get("/api/v1/assessor/search", params={"q": "pools in Hyannis over 300 sq ft"}).json()
        print("search:", s["source"], s["understood"], s["words"], s["query"])
        r = c.put(f"/api/v1/assessor/properties/{pid}/review", json={"status": "follow_up", "note": "=check"},
                  headers=H)  # fmt: skip
        print("review:", r.status_code, r.json())
        r = c.get("/api/v1/assessor/changes.csv")
        print("csv:", r.status_code, r.headers["content-type"], r.text.splitlines()[0][:80])
        r = c.get(f"/api/v1/assessor/photos/{pid}/0/before")
        print("photo (none in this release):", r.status_code, r.json()["error"]["code"])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "~/earthgrep-work/ma-data/release-dev")
