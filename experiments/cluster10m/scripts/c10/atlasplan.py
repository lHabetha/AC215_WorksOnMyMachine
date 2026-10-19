"""The atlas work units (re-read by c10.atlasdriver between units, so phases can be added while it runs).

A unit: {"id", "phase", "cmd" (argv after `python -m`), "minutes" (timeout), "deps" (unit ids), "local" (paths that
must exist on this machine, else the unit runs again after a restart), "expect" (planning minutes)}. Every finished
unit is appended to atlas/manifest.jsonl. FINAL = True once every phase is listed.
"""

from c10.common import DATA

PHASES = ["P0 control", "P0.5 performance", "P1 splits + labels", "P2 core atlas + large objects",
          "P3 feedback + cluster bridge", "P4 text bridge", "P5 20/80/160 m, transfer, re-rank, index, composition",
          "P6 gallery", "P7 change detection"]
FINAL = False
L = DATA.parent.parent / "layers" / "2024"  # /mnt/data/layers/2024
ONE_BLAS = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}  # search workers are threads: one BLAS thread each


def u(uid: str, phase: str, cmd: list[str], minutes: int, deps=(), local=(), expect: int | None = None, env=None,
      fetch: bool = False) -> dict:
    """fetch=True: the local products are uploaded under atlas/ at the same path relative to DATA; after a restart
    they are downloaded instead of recomputed (shared artifacts are never recomputed)."""
    d = {"id": uid, "phase": phase, "cmd": cmd, "minutes": minutes, "deps": list(deps), "local": [str(p) for p in local],
         "expect": expect or minutes // 2}
    if fetch:
        d["fetch"] = {str(p.relative_to(DATA)): str(p) for p in local}
    if env:
        d["env"] = env
    return d


def units() -> list[dict]:
    p05 = "P0.5 performance"
    out = [
        u("inputs", p05, ["c10.atlasinputs"], 30, local=[DATA / "subset.json"], expect=2),
        u("layer_l40", p05, ["c10.studylayers", "--level", "40"], 60, ["inputs"], [DATA / "layer-l40.json"], 2),
        u("layer_l10", p05, ["c10.reingest"], 120, ["inputs"], [DATA / "reingest.json"], 16),
        u("layer_l20", p05, ["c10.studylayers", "--level", "20"], 120, ["inputs"], [DATA / "layer-l20.json"], 4),
        u("layer_l80", p05, ["c10.studylayers", "--level", "80"], 60, ["inputs"], [DATA / "layer-l80.json"], 2),
        u("layer_l160", p05, ["c10.studylayers", "--level", "160"], 60, ["inputs"], [DATA / "layer-l160.json"], 2),
    ]
    for lv in (40, 20, 80, 160):
        out.append(u(f"resident_l{lv}", p05, ["c10.fastexact", "prep", "--level", str(lv)], 90, [f"layer_l{lv}"],
                     [DATA / "resident" / f"l{lv}-all" / "tiles.json"], 5))
    out.append(u("bench", p05, ["c10.benchexact"], 60, ["resident_l40", "layer_l10"], [DATA / "perf" / "bench.json"], 15,
                 env=ONE_BLAS) | {"exclusive": True, "v": 2})
    p1 = "P1 splits + labels"
    lab = DATA / "labels"
    out += [
        u("splits", p1, ["c10.atlassplits"], 20, ["layer_l40"], [lab / "splits.json"], 1, fetch=True),
        u("osm_features", p1, ["c10.atlasosm"], 90, ["inputs"], [lab / "osm-features.parquet"], 20, fetch=True),
        u("concepts_osm", p1, ["c10.atlasconcepts"], 60, ["splits", "osm_features"],
          [lab / "concepts-osm.json", lab / "objects-osm.parquet"], 10, fetch=True),
        u("ext_uswtdb", p1, ["c10.atlasext", "--source", "uswtdb"], 30, ["splits"], [lab / "ext-uswtdb.json"], 2),
        u("ext_eia", p1, ["c10.atlasext", "--source", "eia"], 30, ["splits"], [lab / "ext-eia.json"], 3) | {"v": 2},
        u("ext_cdl", p1, ["c10.atlasext", "--source", "cdl"], 90, ["splits"], [lab / "ext-cdl.json"], 20),
        u("ext_nlcd", p1, ["c10.atlasext", "--source", "nlcd"], 90, ["splits"], [lab / "ext-nlcd.json"], 20),
        u("merge", p1, ["c10.atlasmerge"], 30, ["concepts_osm", "ext_uswtdb", "ext_eia", "ext_cdl", "ext_nlcd"],
          [lab / "concepts.json", lab / "objects.parquet"], 5, fetch=True) | {"v": 2},
    ]
    for i in range(4):
        out.append(u(f"positives_{i}", p1, ["c10.atlaspos", "--part", str(i), "--parts", "4"], 120,
                     ["merge", "layer_l10", "layer_l20", "layer_l80", "layer_l160"], [lab / "pos"], 20) | {"v": 2})
    out.append(u("background", p1, ["c10.atlaspos", "--background"], 120,
                 ["splits", "resident_l40", "resident_l20", "resident_l80", "resident_l160", "layer_l10"],
                 [lab / "bg-l160-test.npz"], 25))
    out += p2_units()
    return out


P2_SIZE = {40: 24, 10: 6}
LO_SIZE = 6


def p2_units() -> list[dict]:
    """P2 batches over the round-robin concept list (only once the list exists): all 40 m batches first (fast), then
    10 m batches interleaved with the large-object experiment."""
    import json

    cf = DATA / "labels" / "concepts.json"
    if not cf.exists():
        return []
    cs = json.loads(cf.read_text())["concepts"]
    big = [c for c in cs if c["type"] == "object" and (c.get("median_area_m2") or 0) >= 1e4 and not c.get("point_dominated")]
    p2 = "P2 core atlas + large objects"
    base = ["merge", "positives_0", "positives_1", "positives_2", "positives_3", "background"]
    out = [u("resident_l10_test", p2, ["c10.fastexact", "prep", "--level", "10", "--split", "test"], 120,
             ["splits", "layer_l10"], [DATA / "resident" / "l10-test" / "tiles.json"], 15)]
    n40 = -(-len(cs) // P2_SIZE[40])
    for b in range(n40):
        out.append(u(f"p2_l40_b{b:02d}", p2, ["c10.atlasp2", "--level", "40", "--batch", str(b), "--size", str(P2_SIZE[40])],
                     45, [*base, "resident_l40"], expect=4, env=ONE_BLAS) | {"exclusive": True})
    n10 = -(-len(cs) // P2_SIZE[10])
    nlo = -(-len(big) // LO_SIZE)
    for b in range(max(n10, nlo)):
        if b < nlo:
            out.append(u(f"lo_b{b:02d}", p2, ["c10.atlaslo", "--batch", str(b), "--size", str(LO_SIZE)], 60,
                         [*base, "resident_l10_test", "resident_l20", "resident_l40", "resident_l80", "resident_l160"],
                         expect=8, env=ONE_BLAS) | {"exclusive": True} | ({"v": 3} if b >= 2 else {}))
        if b < n10:
            out.append(u(f"p2_l10_b{b:02d}", p2, ["c10.atlasp2", "--level", "10", "--batch", str(b), "--size", str(P2_SIZE[10])],
                         60, [*base, "resident_l10_test"], expect=8, env=ONE_BLAS) | {"exclusive": True})
    out.append(u("report_p2", p2, ["c10.atlasreport"], 30, [x["id"] for x in out if x["id"] != "resident_l10_test"], expect=3))
    p2_ids = [x["id"] for x in out if x["id"].startswith(("p2_", "lo_"))]
    p3 = "P3 feedback + cluster bridge"
    p3u = []
    for b in range(-(-len(cs) // 90)):
        p3u.append(u(f"p3_m8_b{b}", p3, ["c10.atlasp3", "m8", "--batch", str(b), "--size", "90"], 60,
                     ["resident_l10_test", *[i for i in p2_ids if i.startswith("p2_l10")]], expect=6, env=ONE_BLAS)
                   | {"exclusive": True})
    for lv, size in ((40, 120), (10, 60)):
        for b in range(-(-len(cs) // size)):
            p3u.append(u(f"p3_m10_l{lv}_b{b}", p3, ["c10.atlasp3", "m10", "--level", str(lv), "--batch", str(b), "--size", str(size)],
                         90, [i for i in p2_ids if i.startswith(f"p2_l{lv}")], expect=12, env=ONE_BLAS) | {"exclusive": True})
    p3u.append(u("report_p3", p3, ["c10.atlasreport"], 30, [x["id"] for x in p3u], expect=3))
    return out + p3u + later_units(cs, p2_ids)


def later_units(cs: list[dict], p2_ids: list[str]) -> list[dict]:
    """P4 text bridge, P5 (levels, transfer, M7, index check, composition), P6 gallery, P7 change detection."""
    l40 = [i for i in p2_ids if i.startswith("p2_l40")]
    l10 = [i for i in p2_ids if i.startswith("p2_l10")]
    ex = {"exclusive": True}
    p4 = "P4 text bridge"
    out = [u("p4_texts", p4, ["c10.atlasp4", "texts"], 60, ["merge"], [DATA / "labels" / "text-emb-bge.npy"], 10,
             fetch=True),
           u("p4_m9_l40", p4, ["c10.atlasp4", "m9", "--level", "40"], 90, ["p4_texts", *l40], expect=15, env=ONE_BLAS) | ex,
           u("p4_m9_l10", p4, ["c10.atlasp4", "m9", "--level", "10"], 120, ["p4_texts", *l10], expect=30, env=ONE_BLAS) | ex]
    for lv, size in ((40, 120), (10, 60)):
        for b in range(-(-len(cs) // size)):
            out.append(u(f"p4_m10z_l{lv}_b{b}", p4, ["c10.atlasp3", "m10", "--level", str(lv), "--batch", str(b), "--size",
                                                   str(size), "--start", "m9"], 90, [f"p4_m9_l{lv}"], expect=12, env=ONE_BLAS) | ex)
    out.append(u("report_p4", p4, ["c10.atlasreport"], 30, [x["id"] for x in out], expect=3))
    p5 = "P5 20/80/160 m, transfer, re-rank, index, composition"
    q = []
    for lv in (20, 80, 160):
        for b in range(-(-len(cs) // 24)):
            q.append(u(f"p5_lev_l{lv}_b{b:02d}", p5, ["c10.atlasp5", "levels", "--level", str(lv), "--batch", str(b), "--size", "24"],
                       45, ["merge", "background", f"resident_l{lv}"], expect=3, env=ONE_BLAS) | ex)
    for lv, size in ((40, 24), (10, 12)):
        for b in range(-(-len(cs) // size)):
            q.append(u(f"p5_transfer_l{lv}_b{b:02d}", p5, ["c10.atlasp5", "transfer", "--level", str(lv), "--batch", str(b), "--size",
                                                          str(size)], 90, ["merge", "background", "resident_l10_test"],
                       expect=6 if lv == 40 else 12, env=ONE_BLAS) | ex)
    for lv, size in ((40, 40), (10, 20)):
        for b in range(-(-len(cs) // size)):
            q.append(u(f"p5_m7_l{lv}_b{b:02d}", p5, ["c10.atlasp5", "m7", "--level", str(lv), "--batch", str(b), "--size", str(size)],
                       90, l40 if lv == 40 else l10, expect=8, env=ONE_BLAS) | ex)
        for b in range(-(-len(cs) // 120)):
            q.append(u(f"p5_index_l{lv}_b{b}", p5, ["c10.atlasp5", "index", "--level", str(lv), "--batch", str(b), "--size", "120"],
                       90, l40 if lv == 40 else l10, expect=10, env=ONE_BLAS) | ex)
    q.append(u("p5_compose", p5, ["c10.atlasp5", "compose"], 60, l40, expect=10, env=ONE_BLAS) | ex)
    q.append(u("report_p5", p5, ["c10.atlasreport"], 30, [x["id"] for x in q], expect=3))
    p6 = "P6 gallery"
    g = [u("p6_gallery", p6, ["c10.atlasp6"], 120, [*l40, *l10], [DATA / "gallery" / "index.html"], 40, env=ONE_BLAS) | ex | {"v": 2},
         u("report_p6", p6, ["c10.atlasreport"], 30, ["p6_gallery"], expect=3)]
    p7 = "P7 change detection"
    c7 = [u("p7_change", p7, ["c10.atlasp7"], 180, l10, [DATA / "results" / "p7" / "change.json"], 60, env=ONE_BLAS) | ex,
          u("report_final", p7, ["c10.atlasreport"], 30, ["p7_change", "report_p6", "report_p5", "report_p4", "report_p3"], expect=3)]
    return out + q + g + c7
