"""v2: read the v1 subset tiles at 10 m again (the local SSD was wiped when the VM stopped).

    python -m c10.reingest
"""

import json
import time
from pathlib import Path

from c10.common import DATA, YEAR, conus_tiles, log, write_json

LAYERS = Path("/mnt/data/layers")


def main() -> None:
    from earthgrep_index.layerview import LayerView
    from earthgrep_ingest.run import ingest

    plan = json.loads((DATA / "subset.json").read_text())
    by_id = {t.tile_id: t for t in conus_tiles()}
    t0 = time.time()
    stats = ingest([by_id[t] for t in plan["tiles"]], YEAR, [10], lambda y, lv: LAYERS / str(y) / f"l{lv}", 24)
    layer = LayerView(LAYERS / str(YEAR) / "l10", plan["tiles"])
    if len(layer.tiles) != len(plan["tiles"]) or layer.n_valid != plan["n_valid"]:
        raise RuntimeError(f"re-read subset differs from v1: {len(layer.tiles)} tiles, {layer.n_valid} cells, {stats}")
    s = time.time() - t0
    write_json(DATA / "reingest.json", {"stats": stats, "s": round(s, 1), "n_valid": layer.n_valid,
                                        "read_decoded_gb_per_s": round(stats["done"] * 8192 * 8192 * 64 / s / 1e9, 3)})
    log("done", n_valid=layer.n_valid, s=round(s))


if __name__ == "__main__":
    main()
