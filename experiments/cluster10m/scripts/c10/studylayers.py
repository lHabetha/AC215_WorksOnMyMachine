"""Study/atlas step: the subset at 20, 80 or 160 m (read from the COGs' 1/2, 1/8, 1/16 overviews) or 40 m (restored
from the bucket's l40 layer).

    python -m c10.studylayers --level 20|40|80|160
"""

import argparse
import json
import time
from pathlib import Path

from c10.common import DATA, YEAR, conus_tiles, log, write_json

LAYERS = Path("/mnt/data/layers")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--level", type=int, required=True, choices=[20, 40, 80, 160])
    args = p.parse_args()
    from earthgrep_index.layerview import LayerView

    plan = json.loads((DATA / "subset.json").read_text())
    t0 = time.time()
    if args.level == 40:
        from c10.osmcompare import restore_l40

        restore_l40(plan["tiles"], plan["zones"])
        stats = {"restored_from": "gs://earthgrep-dev-layers/layers/2024/l40"}
    else:
        from earthgrep_ingest.run import ingest

        by_id = {t.tile_id: t for t in conus_tiles()}
        stats = ingest([by_id[t] for t in plan["tiles"]], YEAR, [args.level], lambda y, lv: LAYERS / str(y) / f"l{lv}", 32)
    lay = LayerView(LAYERS / str(YEAR) / f"l{args.level}", plan["tiles"])
    if len(lay.tiles) != len(plan["tiles"]):
        raise RuntimeError(f"l{args.level}: {len(lay.tiles)} of {len(plan['tiles'])} tiles")
    res = {"level": args.level, "tiles": len(lay.tiles), "n_valid": lay.n_valid, "s": round(time.time() - t0, 1),
           "stats": stats}
    write_json(DATA / f"layer-l{args.level}.json", res)
    log("done", **res)


if __name__ == "__main__":
    main()
