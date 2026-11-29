"""Ask a Claude vision model what changed between the two photos of each view.

    set -a; . ~/.earthgrep/anthropic.env; set +a        # only for this one command, never in the shell profile
    python vlm.py LINKS.jsonl OUT.jsonl --model claude-haiku-5-5 --effort low [--prompt v1] [--only ids.txt] [--limit N]
    python vlm_batch.py LINKS.jsonl OUT.jsonl (same options)   # bulk work: half the price, its own queue

Direct calls: at most 8 at a time. The organisation's limit on CONCURRENT requests is shared with app.earthgrep.com
and dev (29 Nov 2026: 80 at a time ran into it).

Every answer is appended to OUT.jsonl at once with its tokens, cost and time, so a stopped run goes on where it was.
The running cost of every run ever made is in ~/earthgrep-work/ma-data/spend.jsonl (--budget stops a run early).
"""

import argparse
import asyncio
import json
import os
import random
import time
from pathlib import Path

import anthropic

PRICE = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}  # $/MTok
SPEND = Path.home() / "earthgrep-work/ma-data/spend.jsonl"
KINDS = ["new_building", "addition", "outbuilding", "pool", "deck", "solar", "paving", "dock", "demolition",
         "site_work", "other"]  # fmt: skip

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["looked_at", "changes"],
    "properties": {
        "looked_at": {"type": "string", "description": "One or two short sentences: what stands on the property in each photo."},
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "what", "evidence", "certainty", "box"],
                "properties": {
                    "kind": {"type": "string", "enum": KINDS},
                    "what": {"type": "string", "description": "A few words, e.g. 'in-ground pool behind the house'."},
                    "evidence": {"type": "string", "description": "What is there in 2023 at this spot, and what in 2025."},
                    "certainty": {"type": "integer", "description": "0 to 100: how likely it is a real physical change."},
                    "box": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "[left, top, right, bottom] of the changed thing only, 0 to 1000 of the picture's "
                        "width and height, in the 2025 photo (in the 2023 photo for a removed building).",
                    },
                },
            },
        },
    },
}  # fmt: skip

V1 = """You compare two aerial photos of the same property for a town tax assessor. The first photo is from spring \
2023, the second from spring 2025. They show exactly the same ground, north is up. The yellow line is the property. \
Report only lasting physical changes INSIDE the yellow line that can change the assessed value.

Report: a new main building (new_building), a bigger footprint of an existing building (addition), a new garage, barn, \
shed or cottage (outbuilding), a new pool (pool), a new or bigger deck, porch, veranda or patio (deck), new solar \
panels (solar), a clearly new or bigger driveway or paved area (paving), a new dock (dock), a building that is gone \
(demolition), cleared ground or a foundation where the building is not there yet (site_work), another lasting change \
that clearly matters for the value (other).

Most properties have NO change. An empty list is the normal answer. These are NOT changes:
- Shadows. The sun stood on opposite sides in the two flights, so every shadow falls the other way. A part of a roof, \
deck or yard that was dark is now bright, and the other way round.
- Lean. The camera stood elsewhere, so roofs and walls lean another way and a wall can show in one photo only. A roof \
that moved as a whole by a metre or two did not grow.
- Colour, brightness and sharpness. The 2025 photo is sharper: things that were blurred in 2023 (a deck, a shed, steps) \
can look new. Ask yourself whether a blurred version was already there.
- Trees, bushes, lawns, leaves, gardens, and things that were hidden under trees or shadow in 2023.
- Cars, boats, trailers, tents, trampolines, furniture, play sets, piles, tarps and containers.
- A new roof cover on the same building. A pool that was covered in one photo and open in the other.
- Anything outside the yellow line.

A pool in spring is often under a cover: a dark green, black or blue rectangle or oval, often with a paved edge. \
For each candidate, look at the same spot in BOTH photos and compare the shape with fixed things around it before you \
report it. Give a certainty that matches reality: 90 or more only when the change is obvious. When you are not sure, \
report it with a low certainty; do not leave a real possibility out."""

PROMPTS = {"v1": V1}


def cost(model: str, u: dict) -> float:
    i, o = PRICE[model]
    if model == "claude-haiku-5-5" and u["input"] > 100_000:
        i, o = 0.50, 2.50
    return (u["input"] * i + u["output"] * o) / 1e6


def params(model: str, effort: str, prompt: str, row: dict) -> dict:
    """The Messages API call for one view."""
    side = row["bounds"][2] - row["bounds"][0]
    text = f"Each photo is {side:.0f} m ({side * 3.28084:.0f} ft) wide. What changed inside the yellow line?"
    content = [
        {"type": "text", "text": "Photo 1: spring 2023"},
        {"type": "image", "source": {"type": "url", "url": row["a"]}},
        {"type": "text", "text": "Photo 2: spring 2025"},
        {"type": "image", "source": {"type": "url", "url": row["b"]}},
        {"type": "text", "text": text},
    ]
    return {"model": model, "max_tokens": 16000, "system": prompt, "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}}}  # fmt: skip


def record(row: dict, model: str, r, batch: bool = False) -> dict:
    """One line of the output file from a Claude message."""
    u = {"input": r.usage.input_tokens, "output": r.usage.output_tokens}
    out = {"parcel_id": row["parcel_id"], "view": row["view"], "model": model, "stop": r.stop_reason, **u,
           "usd": cost(model, u) * (0.5 if batch else 1)}  # fmt: skip
    body = next((x.text for x in r.content if x.type == "text"), "")
    try:
        out["answer"] = json.loads(body) if r.stop_reason == "end_turn" else None
    except ValueError:
        out["answer"] = None
    return out


async def ask(client, model: str, effort: str, prompt: str, row: dict) -> dict:
    t = time.monotonic()
    r = await client.messages.create(**params(model, effort, prompt, row))
    return {**record(row, model, r), "s": round(time.monotonic() - t, 2)}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("links")
    ap.add_argument("out")
    ap.add_argument("--model", default="claude-haiku-5-5", choices=list(PRICE))
    ap.add_argument("--effort", default="low")
    ap.add_argument("--prompt", default="v1", choices=list(PROMPTS))
    ap.add_argument("--only")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--jobs", type=int, default=8, choices=range(1, 9), help="the concurrency limit is shared with app and dev")
    ap.add_argument("--budget", type=float, default=5.0, help="stop this run after this many dollars")
    a = ap.parse_args()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set for this command")
    rows = [json.loads(x) for x in open(a.links)]
    if a.only:
        ids = set(Path(a.only).read_text().split())
        rows = [r for r in rows if r["parcel_id"] in ids]
    if a.limit:
        rows = rows[: a.limit]
    done = set()
    if os.path.exists(a.out):
        done = {(d["parcel_id"], d["view"]) for d in map(json.loads, open(a.out)) if d.get("answer")}
    todo = [r for r in rows if (r["parcel_id"], r["view"]) not in done]
    client = anthropic.AsyncAnthropic(max_retries=6, timeout=120)
    sem, spent, n, bad, t0, errs = asyncio.Semaphore(a.jobs), 0.0, 0, 0, time.monotonic(), {}
    print(f"{len(rows)} views, {len(todo)} to do, {a.model} effort {a.effort} prompt {a.prompt}", flush=True)
    with open(a.out, "a") as f:

        async def one(row: dict) -> None:
            nonlocal spent, n, bad
            async with sem:
                if spent >= a.budget:
                    return
                try:
                    d = await ask(client, a.model, a.effort, PROMPTS[a.prompt], row)
                except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
                    bad += 1
                    k = f"{type(e).__name__} {getattr(e, 'status_code', '')} {str(getattr(e, 'message', ''))[:120]}"
                    errs[k.split("https://")[0]] = errs.get(k.split("https://")[0], 0) + 1  # never print a link
                    await asyncio.sleep(random.random())
                    return
                spent += d["usd"]
                n += 1
                bad += d["answer"] is None
                f.write(json.dumps({**d, "prompt": a.prompt, "effort": a.effort}) + "\n")
                f.flush()
                if n % 500 == 0:
                    print(f"{n} done, {bad} bad, ${spent:.2f}, {time.monotonic() - t0:.0f} s", flush=True)

        await asyncio.gather(*(one(r) for r in todo))
    wall = time.monotonic() - t0
    with open(SPEND, "a") as f:
        f.write(json.dumps({"at": time.strftime("%F %T"), "run": Path(a.out).name, "model": a.model, "n": n,
                            "usd": round(spent, 4)}) + "\n")  # fmt: skip
    total = sum(json.loads(x)["usd"] for x in open(SPEND))
    print(f"done {n}, bad {bad}, ${spent:.3f} (${spent / max(n, 1):.5f} each), {wall:.0f} s | all runs ${total:.2f}")
    if errs:
        print("errors:", errs)
    if spent >= a.budget:
        print("STOPPED: budget reached")


if __name__ == "__main__":
    asyncio.run(main())
