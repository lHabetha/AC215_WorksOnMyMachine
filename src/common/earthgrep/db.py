"""Postgres access for the MS2 services: schema migrations and the `query_runs` log (asyncpg, one short connection
per call: a few writes per job do not need a pool).

    python -m earthgrep.db migrate          # apply src/common/earthgrep/migrations/*.sql not yet applied
                                            # (the API also runs this at start-up; safe to run twice)

DATABASE_URL comes from the environment (infra/compose/app.yml points it at eg-core)."""

import argparse
import asyncio
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_LOCK = 2026_10_20  # pg_advisory_lock key: two App VMs starting at once apply each migration only once

QUERY_RUN_JSON = (
    "error",
    "plan",
    "seeds",
    "query_vector_stats",
    "search_stats",
    "sites",
    "verdicts",
    "models",
    "tokens",
    "timings",
    "budget",
    "events",
)
QUERY_RUN_TEXT = (
    "job_id",
    "session_id",
    "user_id",
    "conversation_id",
    "client_msg_id",
    "text",
    "status",
    "layer",
    "build_id",
    "code_version",
)


async def migrate(dsn: str) -> list[str]:
    """Apply every migration file not yet recorded in schema_migrations, in name order. Returns the applied names."""
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=10)
    applied: list[str] = []
    try:
        await conn.execute("SELECT pg_advisory_lock($1)", _LOCK)
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, applied_at timestamptz DEFAULT now())"
        )
        done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
        for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if f.name in done:
                continue
            async with conn.transaction():
                await conn.execute(f.read_text())
                await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", f.name)
            applied.append(f.name)
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", _LOCK)
        await conn.close()
    return applied


def _ts(v: Any) -> datetime:
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if isinstance(v, str) else v


async def insert_query_run(dsn: str, row: dict[str, Any]) -> None:
    """Insert one query_runs row (a re-run of the same job_id replaces the old row)."""
    import asyncpg

    cols = [*QUERY_RUN_TEXT, *QUERY_RUN_JSON, "cost_usd", "created_at"]
    vals: list[Any] = [row.get(c) for c in QUERY_RUN_TEXT]
    vals += [None if row.get(c) is None else json.dumps(row[c], default=str) for c in QUERY_RUN_JSON]
    vals += [row.get("cost_usd"), _ts(row["created_at"])]
    casts = [""] * len(QUERY_RUN_TEXT) + ["::jsonb"] * len(QUERY_RUN_JSON) + ["", ""]
    placeholders = ", ".join(f"${i + 1}{c}" for i, c in enumerate(casts))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "job_id")
    sql = (
        f"INSERT INTO query_runs ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (job_id) DO UPDATE SET {updates}, finished_at = now()"
    )
    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        await conn.execute(sql, *vals)
    finally:
        await conn.close()


async def insert_agent_trace(dsn: str, row: dict[str, Any]) -> None:
    """One agent_traces row (job_id, trace_uri, prompt_version, models, steps, tokens_in/out, usd)."""
    import asyncpg

    cols = ["job_id", "trace_uri", "prompt_version", "models", "steps", "tokens_in", "tokens_out", "usd"]
    vals = [json.dumps(row.get(c)) if c == "models" else row.get(c) for c in cols]
    placeholders = ", ".join(f"${i + 1}" + ("::jsonb" if c == "models" else "") for i, c in enumerate(cols))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols[1:])
    sql = (
        f"INSERT INTO agent_traces ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (job_id) DO UPDATE SET {updates}"
    )
    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        await conn.execute(sql, *vals)
    finally:
        await conn.close()


# ---- v2 chat messages and the cost ledger (migrations 0004, 0006) ----------------------------------------------------

# A finished agent message's cost is the sum of its ledger rows. Ledger rows can land after the message finished
# (the Meter's spool flushes late), so the sweeper re-adds them for messages finished in the last `window`.
_FILL_COSTS = """
UPDATE messages m SET cost_usd = l.usd
FROM (SELECT message_id, sum(usd) AS usd FROM llm_calls WHERE message_id IS NOT NULL GROUP BY message_id) l
WHERE m.id = l.message_id AND m.role = 'agent' AND m.status IN ('done', 'failed', 'cancelled')
  AND coalesce(m.finished_at, m.created_at) > now() - $1::interval
  AND m.cost_usd IS DISTINCT FROM l.usd
"""


async def fill_message_costs(dsn: str, window: timedelta = timedelta(days=2)) -> int:
    """Set cost_usd of finished agent messages from the llm_calls ledger; returns how many changed."""
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        done = await conn.execute(_FILL_COSTS, window)
    finally:
        await conn.close()
    return int(done.split()[-1])


async def fail_job_message(dsn: str, job_id: str, kind: str = "error") -> bool:
    """Mark the agent message of a job that died as failed (status failed, kind error); True if one was open."""
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        done = await conn.execute(
            "UPDATE messages SET status = 'failed', kind = $2, finished_at = now() "
            "WHERE job_id = $1 AND role = 'agent' AND status IN ('queued', 'running')",
            job_id,
            kind,
        )
    finally:
        await conn.close()
    return done != "UPDATE 0"


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m earthgrep.db")
    ap.add_argument("command", choices=["migrate"])
    args = ap.parse_args()
    if args.command == "migrate":
        print("applied:", asyncio.run(migrate(os.environ["DATABASE_URL"])) or "nothing (up to date)")


if __name__ == "__main__":
    main()
