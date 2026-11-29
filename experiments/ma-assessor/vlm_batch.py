"""vlm.py through the Message Batches API: half the price and not part of the live concurrency limit.

    python vlm_batch.py LINKS.jsonl OUT.jsonl --model ... --effort ... [--prompt v1] [--only ids.txt] [--max-usd 20]

Submits what OUT.jsonl does not have yet (the batch ids are kept in OUT.jsonl.batches, so a killed run only waits and
collects, it never pays twice), waits, and appends the answers. The links must outlive the batch. Before it submits,
it estimates the cost from --est (dollars per view) and refuses to go over --max-usd.
"""

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

import anthropic

from vlm import PRICE, PROMPTS, SPEND, params, record

CHUNK = 5000


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("links")
    ap.add_argument("out")
    ap.add_argument("--model", default="claude-haiku-5-5", choices=list(PRICE))
    ap.add_argument("--effort", default="low")
    ap.add_argument("--prompt", default="v1", choices=list(PROMPTS))
    ap.add_argument("--only")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--est", type=float, default=0.0005, help="expected dollars per view (batch price)")
    ap.add_argument("--max-usd", type=float, default=5.0)
    ap.add_argument("--submit-only", action="store_true")
    a = ap.parse_args()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set for this command")
    client = anthropic.Anthropic(max_retries=5)
    rows = [json.loads(x) for x in open(a.links)]
    if a.only:
        ids = set(Path(a.only).read_text().split())
        rows = [r for r in rows if r["parcel_id"] in ids]
    rows = rows[: a.limit] if a.limit else rows
    by_id = {f"{r['parcel_id']}-{r['view']}": r for r in rows}
    book = Path(a.out + ".batches")
    batches = [json.loads(x) for x in book.read_text().splitlines()] if book.exists() else []
    collected = {b["id"] for b in batches if b.get("collected")}
    pending = [b for b in batches if not b.get("collected") and b["id"] not in collected]
    done = set()
    if os.path.exists(a.out):
        done = {f"{d['parcel_id']}-{d['view']}" for d in map(json.loads, open(a.out)) if d.get("answer")}
    if not pending:
        todo = [k for k in by_id if k not in done]
        est = len(todo) * a.est
        print(f"{len(rows)} views, {len(todo)} to do, about ${est:.2f}", flush=True)
        if est > a.max_usd:
            raise SystemExit(f"refused: over --max-usd {a.max_usd}")
        for i in range(0, len(todo), CHUNK):
            req = [{"custom_id": k, "params": params(a.model, a.effort, PROMPTS[a.prompt], by_id[k])}
                   for k in todo[i : i + CHUNK]]  # fmt: skip
            b = client.messages.batches.create(requests=req)
            entry = {"id": b.id, "n": len(req), "at": time.strftime("%F %T")}
            with open(book, "a") as f:
                f.write(json.dumps(entry) + "\n")
            pending.append(entry)
            print("submitted", b.id, len(req), flush=True)
    if a.submit_only:
        return
    t0, spent, n, kinds = time.time(), 0.0, 0, Counter()
    for entry in pending:
        while True:
            b = client.messages.batches.retrieve(entry["id"])
            if b.processing_status == "ended":
                break
            c = b.request_counts
            print(f"{time.time() - t0:.0f} s: {c.processing} processing, {c.succeeded} ok, {c.errored} errors", flush=True)
            time.sleep(60)
        with open(a.out, "a") as f:
            for res in client.messages.batches.results(entry["id"]):
                kinds[res.result.type] += 1
                if res.result.type != "succeeded":
                    if res.result.type == "errored":
                        kinds["error: " + str(res.result.error)[:160].split("https://")[0]] += 1
                    continue
                row = by_id.get(res.custom_id)
                if row is None:
                    continue
                d = record(row, a.model, res.result.message, batch=True)
                spent, n = spent + d["usd"], n + 1
                kinds["no answer"] += d["answer"] is None
                f.write(json.dumps({**d, "prompt": a.prompt, "effort": a.effort}) + "\n")
        with open(book, "a") as f:
            f.write(json.dumps({"id": entry["id"], "collected": True}) + "\n")
    with open(SPEND, "a") as f:
        f.write(json.dumps({"at": time.strftime("%F %T"), "run": Path(a.out).name + " (batch)", "model": a.model,
                            "n": n, "usd": round(spent, 4)}) + "\n")  # fmt: skip
    total = sum(json.loads(x)["usd"] for x in open(SPEND))
    print(f"done {n} in {time.time() - t0:.0f} s, ${spent:.3f} (${spent / max(n, 1):.5f} each), {dict(kinds)} | all ${total:.2f}")


if __name__ == "__main__":
    main()
