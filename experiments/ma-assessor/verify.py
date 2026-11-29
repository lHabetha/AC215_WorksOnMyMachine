"""The second look: for each candidate change, close-up photos of both years and one strict question.

    python verify.py LINKS.jsonl OUT.jsonl [--model ...] [--effort medium] [--max-usd 5] [--est 0.0012]

LINKS.jsonl comes from presign.py on the folder of crops.py (two rows per candidate: 0 the close-up, 1 the
surroundings). Runs through the Message Batches API like vlm_batch.py: batch ids are kept in OUT.jsonl.batches, so a
killed run collects and never pays twice. Each output line: the candidate, the answer, tokens and cost.
"""

import argparse
import json
import os
import time
from collections import Counter, defaultdict
from pathlib import Path

import anthropic

from vlm import KINDS, PRICE, SPEND, cost

CHUNK = 4000
WHY_NOT = ["real_change", "shadow", "lean_or_view_angle", "blur_or_brightness", "season_or_plants", "movable_thing",
           "was_there_before", "hidden_before", "same_thing_resurfaced", "outside_property", "too_small", "other"]  # fmt: skip

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["in_2023", "in_2025", "against", "verdict", "certainty", "kind", "label", "summary", "outline"],
    "properties": {
        "in_2023": {"type": "string", "description": "What is at this exact spot in the 2023 photo."},
        "in_2025": {"type": "string", "description": "What is at this exact spot in the 2025 photo."},
        "against": {"type": "string", "description": "The best argument that nothing lasting changed here."},
        "verdict": {"type": "string", "enum": WHY_NOT},
        "certainty": {"type": "integer", "description": "0 to 100: how likely it is a real, lasting change on this "
                      "property that meets the sizes in the rules. Low when the verdict is not real_change."},
        "kind": {"type": "string", "enum": KINDS},
        "label": {"type": "string", "description": "2 to 4 words, sentence case, e.g. 'In-ground pool'."},
        "summary": {"type": "string", "description": "One plain sentence for the assessor, WITHOUT any size and without "
                    "guesses, e.g. 'New in-ground pool behind the house.'"},
        "outline": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}},
                    "description": "The outline of the changed part ONLY, 4 to 12 points [x, y], 0 to 1000 of the close-up, "
                    "in the 2025 close-up (2023 close-up for a removed building). Follow its edges closely, at ground or roof "
                    "edge, without its shadow. For an addition or a bigger deck or driveway, only the new part. "
                    "[] when nothing changed."},
    },
}  # fmt: skip

SYSTEM = """You check one possible change on a property for a town tax assessor. Someone else pointed at this spot; \
many of these pointers are wrong, so start from the idea that nothing changed and let the photos convince you.

You get four aerial photos: a close-up and its wider surroundings, each in spring 2023 and in spring 2025. Both years \
show exactly the same ground, north is up. The yellow line is the property line. The white frame in the wider photos is \
the close-up. The possible change is near the middle of the close-up.

What fools people here:
- Shadows: the sun stood on opposite sides in the two flights. Every shadow falls the other way, so parts that were \
black in 2023 are visible in 2025. A thing that was merely hidden in shadow or under a tree in 2023 is not new: say \
hidden_before unless you can see bare ground at that spot in 2023.
- View angle: roofs and walls lean another way, so a wall, a lower roof or a deck can show in one photo only.
- The 2023 photo is blurred and 2025 is sharp. A soft grey patch in 2023 can be the same deck, shed or patio.
- Cars, boats, trailers, containers, tents, tarps, furniture, trampolines, wood piles. Lawn, leaves, gardens, snow fences.
- A new roof cover or new paint on the same building, a resurfaced driveway, a pool cover on or off.

It counts only when it is a lasting physical change, more than half of it is on this property, and it has the minimum \
size: addition 40 sq ft; deck, porch or patio 80 sq ft; outbuilding 60 sq ft; paving 300 sq ft (also gravel that \
replaced lawn or trees); solar 4 panels; any pool.

Kinds: new_building (new main building on a lot without one, or replacing a demolished one), addition (the main \
building's footprint grew, attached garage, or a clear second storey), outbuilding (new detached garage, barn, shed, \
cottage, pool house), pool (in-ground or above-ground, also under a cover), deck (deck, porch, veranda, patio), solar, \
paving (driveway, parking, court), dock, demolition (a building is gone), site_work (cleared for building, foundation, \
pool hole, building not there yet), other (a tennis court, a large wall, a hot tub). A building that already had its roof in 2023 is not new.

First describe the spot in each year, then give the best argument against a change, then decide. Use fixed things \
(house corners, the driveway, the property line) to be sure that you compare the same spot. Certainty must match \
reality: of the things you give 90, nine in ten must be real. When the photos cannot settle it, stay between 25 and 60."""


def params(model: str, effort: str, rows: dict[int, dict]) -> dict:
    near, wide = rows[0], rows[1]
    c = near["cand"]
    side = near["bounds"][2] - near["bounds"][0]
    w2 = wide["bounds"][2] - wide["bounds"][0]
    content: list[dict] = []
    for text, url in (("Close-up, spring 2023", near["a"]), ("Close-up, spring 2025", near["b"]),
                      ("Surroundings, spring 2023", wide["a"]), ("Surroundings, spring 2025", wide["b"])):  # fmt: skip
        content += [{"type": "text", "text": text}, {"type": "image", "source": {"type": "url", "url": url}}]
    content.append({"type": "text", "text": (
        f"The close-up is {side:.0f} m ({side * 3.28084:.0f} ft) wide, the surroundings {w2 * 3.28084:.0f} ft. "
        f"The pointer says: possible {c['kind']}. Is there a real change near the middle of the close-up?"
    )})  # fmt: skip
    return {"model": model, "max_tokens": 16000, "system": SYSTEM, "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}}}  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("links")
    ap.add_argument("out")
    ap.add_argument("--model", default="claude-haiku-5-5", choices=list(PRICE))
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--est", type=float, default=0.0012)
    ap.add_argument("--max-usd", type=float, default=5.0)
    ap.add_argument("--submit-only", action="store_true")
    a = ap.parse_args()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set for this command")
    client = anthropic.Anthropic(max_retries=5)
    rows: dict[str, dict[int, dict]] = defaultdict(dict)
    for line in open(a.links):
        r = json.loads(line)
        rows[r["parcel_id"]][r["view"]] = r
    book = Path(a.out + ".batches")
    log = [json.loads(x) for x in book.read_text().splitlines()] if book.exists() else []
    got = {b["id"] for b in log if b.get("collected")}
    pending = [b for b in log if not b.get("collected") and b["id"] not in got]
    done = {json.loads(x)["id"] for x in open(a.out)} if os.path.exists(a.out) else set()
    if not pending:
        todo = [k for k in rows if k not in done and len(rows[k]) == 2]
        print(f"{len(rows)} candidates, {len(todo)} to do, about ${len(todo) * a.est:.2f}", flush=True)
        if len(todo) * a.est > a.max_usd:
            raise SystemExit(f"refused: over --max-usd {a.max_usd}")
        for i in range(0, len(todo), CHUNK):
            part = todo[i : i + CHUNK]
            b = client.messages.batches.create(
                requests=[{"custom_id": k, "params": params(a.model, a.effort, rows[k])} for k in part]
            )
            entry = {"id": b.id, "n": len(part), "at": time.strftime("%F %T")}
            with open(book, "a") as f:
                f.write(json.dumps(entry) + "\n")
            pending.append(entry)
            print("submitted", b.id, len(part), flush=True)
    if a.submit_only:
        return
    t0, spent, n, kinds = time.time(), 0.0, 0, Counter()
    for entry in pending:
        while (b := client.messages.batches.retrieve(entry["id"])).processing_status != "ended":
            print(f"{time.time() - t0:.0f} s: {b.request_counts.processing} processing", flush=True)
            time.sleep(60)
        with open(a.out, "a") as f:
            for res in client.messages.batches.results(entry["id"]):
                kinds[res.result.type] += 1
                if res.result.type != "succeeded" or res.custom_id not in rows:
                    continue
                m = res.result.message
                u = {"input": m.usage.input_tokens, "output": m.usage.output_tokens}
                usd = cost(a.model, u) * 0.5
                spent, n = spent + usd, n + 1
                body = next((x.text for x in m.content if x.type == "text"), "")
                try:
                    ans = json.loads(body) if m.stop_reason == "end_turn" else None
                except ValueError:
                    ans = None
                if ans is None:
                    kinds["no answer"] += 1
                    continue
                near = rows[res.custom_id][0]
                f.write(json.dumps({"id": res.custom_id, "cand": near["cand"], "bounds": near["bounds"], "answer": ans,
                                    "model": a.model, "effort": a.effort, **u, "usd": usd}) + "\n")  # fmt: skip
        with open(book, "a") as f:
            f.write(json.dumps({"id": entry["id"], "collected": True}) + "\n")
    with open(SPEND, "a") as f:
        f.write(json.dumps({"at": time.strftime("%F %T"), "run": Path(a.out).name + " (batch)", "model": a.model,
                            "n": n, "usd": round(spent, 4)}) + "\n")  # fmt: skip
    total = sum(json.loads(x)["usd"] for x in open(SPEND))
    print(f"done {n} in {time.time() - t0:.0f} s, ${spent:.3f} (${spent / max(n, 1):.5f} each), {dict(kinds)} | all ${total:.2f}")


if __name__ == "__main__":
    main()
