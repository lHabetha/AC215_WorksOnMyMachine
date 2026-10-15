"""Showdown report: summary and per-query tables (markdown) and an HTML page with the top objects per method.

    python -m bench40m.showdown_report --tag TAG [--data-dir /mnt/data] [--out-dir DIR]

Reads the evaluation (bench40m.showdown_eval) and the method runs of a tag; every number comes from those files.
"Missed" objects are M0's top-50 objects with an OSM hit whose features no object of the method's top 200 hits.
The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0);
map data (c) OpenStreetMap contributors, ODbL.
"""

import argparse
import html
import json
import re
from pathlib import Path

import numpy as np

from bench40m import runinfo
from bench40m.showdown import KS, load_method, method_dir, method_runs
from earthgrep.config import Settings


def _med(xs: list[float]) -> float | None:
    return float(np.median(xs)) if xs else None


def _f(x: float | None, digits: int = 3) -> str:
    return "n/a" if x is None else f"{x:.{digits}f}"


def _numbers(config: str) -> list[float]:
    return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", config)]


def configs(lists: dict) -> list[tuple[str, str]]:
    """(method, config) pairs, configs in the order of their numbers (n16 before n64 before n256)."""
    return sorted(
        {(m, k.split("|")[1]) for m, per in lists.items() for k in per}, key=lambda mc: (mc[0], _numbers(mc[1]))
    )


def summary_rows(ev: dict, meta: dict) -> list[list[str]]:
    rows = []
    for m, cfg in configs({m: v["lists"] for m, v in ev["methods"].items()}):
        per = ev["methods"][m]["lists"]
        rec = {
            k: _med([r["recall_vs_M0"] for key, r in per.items() if key.split("|")[1:] == [cfg, str(k)]]) for k in KS
        }
        big = [r for key, r in per.items() if key.split("|")[1] == cfg and "precision" in r]
        recs = [r for r in meta[m]["records"] if r["config"] == cfg]
        t = {k: _med([r["median_total_s"] for r in recs if r["k"] == k]) for k in KS}
        once = meta[m].get("build_s", meta[m].get("load_s"))
        rows.append(
            [
                m,
                cfg,
                *(_f(rec[k]) for k in KS),
                _f(_med([r["precision"] for r in big])),
                _f(_med([r["osm_recall"] for r in big]), 4),
                *(_f(t[k] * 1000 if t[k] is not None else None, 0) for k in KS),
                _f(once, 0),
                _f(meta[m]["resident_bytes"] / 1e9, 0),
                _f(meta[m]["peak_rss_gb"], 0),
            ]
        )
    return rows


def table(head: list[str], rows: list[list[str]]) -> str:
    return "\n".join(
        ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(r) + " |" for r in rows]
    )


SUMMARY_HEAD = [
    "method",
    "config",
    "recall@100 vs M0",
    "recall@1k",
    "recall@10k",
    "precision@50 objects",
    "OSM recall (top 200)",
    "ms/query K=100",
    "K=1k",
    "K=10k",
    "build/load s",
    "RAM GB (resident)",
    "peak RSS GB (incl. mapped tiles)",
]


def query_rows(ev: dict, meta: dict, qid: str) -> list[list[str]]:
    rows = []
    for m, cfg in configs({m: v["lists"] for m, v in ev["methods"].items()}):
        per = ev["methods"][m]["lists"]
        key = f"{qid}|{cfg}|{max(KS)}"
        if key not in per:
            continue
        r = per[key]
        t = [
            x["median_total_s"]
            for x in meta[m]["records"]
            if x["query"] == qid and x["config"] == cfg and x["k"] == max(KS)
        ]
        regions = ", ".join(f"{k}: {v}" for k, v in sorted(r.get("hits_by_region", {}).items()))
        rows.append(
            [
                m,
                cfg,
                _f(r["recall_vs_M0"]),
                _f(r.get("precision")),
                _f(r.get("osm_recall"), 4),
                str(r.get("objects", "")),
                _f(t[0] * 1000 if t else None, 0),
                regions or "none",
            ]
        )
    return rows


QUERY_HEAD = [
    "method",
    "config",
    "recall@10k vs M0",
    "precision@50",
    "OSM recall",
    "objects",
    "ms (K=10k)",
    "hits by region (top 50)",
]


def missed(ev: dict, qid: str, m: str, cfg: str) -> list[dict]:
    m0 = ev["methods"]["M0"]["lists"][f"{qid}|exact|{max(KS)}"]
    got = set(ev["methods"][m]["lists"][f"{qid}|{cfg}|{max(KS)}"]["found"])
    return [o for o in m0["top"] if o["hits"] and not set(o["hits"]) & got]


def html_page(ev: dict, meta: dict, seeds: dict, md_summary: str) -> str:
    names = ev["feature_names"]
    concept_of = {q["query_id"]: q["concept"] for q in seeds["queries"]}
    parts = [
        "<!doctype html><meta charset='utf-8'><title>Showdown report</title>",
        "<style>body{font:14px system-ui;margin:24px;max-width:1200px}td,th{border:1px solid #ccc;padding:2px 6px}"
        "table{border-collapse:collapse;margin:8px 0}.hit{color:#0a7d2c}.miss{color:#a33}</style>",
        f"<h1>Showdown {html.escape(ev['tag'])}</h1><p>Evaluation run {html.escape(ev['run_id'])}. "
        "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. "
        "Map data &copy; OpenStreetMap contributors, ODbL.</p><pre>" + html.escape(md_summary) + "</pre>",
    ]
    for qid in sorted({k.split("|")[0] for k in ev["methods"]["M0"]["lists"]}):
        concept = concept_of[qid]
        parts.append(f"<h2>{html.escape(qid)}</h2>")
        for m, cfg in configs({m: v["lists"] for m, v in ev["methods"].items()}):
            r = ev["methods"][m]["lists"].get(f"{qid}|{cfg}|{max(KS)}")
            if r is None or "top" not in r:
                continue
            parts.append(
                f"<h3>{m} {html.escape(cfg)}: top 20 objects</h3><table><tr><th>#</th><th>score</th>"
                "<th>cells</th><th>OSM</th><th>map</th></tr>"
            )
            for i, o in enumerate(r["top"][:20], 1):
                osm = "; ".join(html.escape(names[concept][h]) for h in o["hits"]) or "-"
                cls = "hit" if o["hits"] else "miss"
                parts.append(
                    f"<tr class='{cls}'><td>{i}</td><td>{o['score']}</td><td>{o['cells']}</td><td>{osm}</td>"
                    f"<td><a href='{o['gmaps']}'>{o['lat']}, {o['lon']}</a></td></tr>"
                )
            parts.append("</table>")
            if m != "M0":
                gone = missed(ev, qid, m, cfg)
                items = "".join(
                    f"<li><a href='{o['gmaps']}'>{o['lat']}, {o['lon']}</a> "
                    f"{'; '.join(html.escape(names[concept][h]) for h in o['hits'])}</li>"
                    for o in gone
                )
                parts.append(f"<p>M0 hits this configuration misses: {len(gone)}</p><ul>{items}</ul>")
    return "\n".join(parts)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tag", required=True)
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--out-dir", type=Path, help="default: the tag's work directory")
    args = p.parse_args()
    d = method_dir(args.data_dir, args.tag)
    ev = json.loads((args.data_dir / "runs" / (d / "eval.run").read_text().strip() / "showdown-eval.json").read_text())
    meta = {m: load_method(r)["meta"] for m, r in method_runs(args.data_dir, args.tag).items()}
    seeds = json.loads(args.seeds.read_text())
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "showdown-report")
    md = [
        f"# Showdown {args.tag}",
        "",
        f"Report run `{run_id}`; evaluation run `{ev['run_id']}`; method runs "
        + ", ".join(f"{m} `{v['run_id']}`" for m, v in ev["methods"].items())
        + ". OSM reference features in CONUS: "
        + ", ".join(f"{c} {n}" for c, n in ev["osm_counts"].items())
        + ".",
        "",
        "Medians over the queries. Recall@K against M0 (exact). Objects from each list's top 10,000 cells.",
        "",
        table(SUMMARY_HEAD, summary_rows(ev, meta)),
    ]
    for qid in sorted({k.split("|")[0] for k in ev["methods"]["M0"]["lists"]}):
        md += ["", f"## {qid}", "", table(QUERY_HEAD, query_rows(ev, meta, qid))]
    out = args.out_dir or d
    out.mkdir(parents=True, exist_ok=True)
    (out / "showdown-report.md").write_text("\n".join(md) + "\n")
    (out / "showdown-report.html").write_text(html_page(ev, meta, seeds, "\n".join(md[:7])))
    runinfo.finish(run_dir, {}, outputs=[str(out / "showdown-report.md"), str(out / "showdown-report.html")])
    print(json.dumps({"run_id": run_id, "report": str(out / "showdown-report.md")}))


if __name__ == "__main__":
    main()
