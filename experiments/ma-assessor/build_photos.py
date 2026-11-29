"""The app's pictures: for every parcel and view an aligned 2023 and 2025 JPEG without any drawing (the app draws the
parcel line itself), back to back in pack files that the API reads by byte range.

    python build_photos.py <town ids, comma separated> <out dir> <pack name prefix>
    -> <out>/photos-<prefix>-<nnn>.pack, <out>/photos-<prefix>.jsonl (the `photo` columns of docs/assessor/CONTRACT.md)

2025 comes from its 7.5 cm photo and 2023 from its 15 cm photo, both at the same size of up to MAX_PX pixels, so that
the two pictures lie exactly on top of each other. Pack names must be new for every build: packs are never overwritten.
"""

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2

import photos
from export_views import rings, views
from sheets import parcels, structures

MAX_PX, QUALITY, CHUNK = 1280, 80, 600


def jpeg(a) -> bytes:
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(a, cv2.COLOR_RGB2BGR),
                           [cv2.IMWRITE_JPEG_QUALITY, QUALITY, cv2.IMWRITE_JPEG_PROGRESSIVE, 1,
                            cv2.IMWRITE_JPEG_OPTIMIZE, 1])  # fmt: skip
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return buf.tobytes()


def chunk(job) -> tuple[list[dict], list[str]]:
    no, locs, out, prefix = job
    name = f"photos-{prefix}-{no:03d}.pack"
    rows, bad, off = [], [], 0
    with open(f"{out}/{name}", "wb") as f:
        for loc in locs:
            g = parcels().geometry.loc[loc]
            vs = views(loc)
            for v, w in enumerate(vs):
                w = photos.snap(w)
                side = w[2] - w[0]
                px = min(MAX_PX, round(side / (photos.RES / 2)))
                a, b, sh = photos.pair_rgb(w, px)
                blank = max(float((x.max(-1) == 0).mean()) for x in (a, b))
                if blank > 0.5:
                    bad.append(f"{loc}/{v}")
                    continue
                ja, jb = jpeg(a), jpeg(b)
                f.write(ja)
                f.write(jb)
                label = "Whole property" if len(vs) == 1 and side < 150 else f"Area {v + 1} of {len(vs)}"
                rows.append({
                    "parcel_id": loc, "view": v, "label": label, "west": round(w[0], 2), "south": round(w[1], 2),
                    "east": round(w[2], 2), "north": round(w[3], 2), "px": px, "m_per_px": round(side / px, 5),
                    "outline": rings(g, w), "before_pack": name, "before_off": off, "before_len": len(ja),
                    "after_pack": name, "after_off": off + len(ja), "after_len": len(jb),
                    "shift_m": round(float((sh[0] ** 2 + sh[1] ** 2) ** 0.5), 3),
                })  # fmt: skip
                off += len(ja) + len(jb)
    return rows, bad


def main(towns: str, out: str, prefix: str) -> None:
    Path(out).mkdir(parents=True, exist_ok=True)
    if list(Path(out).glob(f"photos-{prefix}-*.pack")):
        raise SystemExit("packs with this prefix exist: use a new prefix")
    ids = {int(t) for t in towns.split(",")}
    p = parcels()
    locs = sorted(p.index[p.town_id.isin(ids)])
    structures()
    jobs = [(i // CHUNK, locs[i : i + CHUNK], out, prefix) for i in range(0, len(locs), CHUNK)]
    t0, n, size, bad = time.time(), 0, 0, []
    with ProcessPoolExecutor(60) as ex, open(f"{out}/photos-{prefix}.jsonl", "w") as f:
        for rows, b in ex.map(chunk, jobs):
            bad += b
            for r in rows:
                n, size = n + 1, size + r["before_len"] + r["after_len"]
                f.write(json.dumps(r) + "\n")
    print(f"{len(locs)} parcels, {n} views, {size / 1e9:.1f} GB in {len(jobs)} packs, {time.time() - t0:.0f} s; "
          f"{len(bad)} views without a photo: {bad[:10]}")  # fmt: skip


if __name__ == "__main__":
    main(*sys.argv[1:4])
