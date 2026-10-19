"""Atlas P4: M9 zero-shot text bridge and M9b "lookup" baseline.

    python -m c10.atlasp4 texts            # concept texts + sentence embeddings (shared artifact)
    python -m c10.atlasp4 m9 --level 40    # 5-fold over concepts: text -> probe direction; exact search on TEST

Texts per concept: a readable name ("pitch (leisure)", "almonds (crop field)", ...), the English OSM wiki
description of the tag from the taginfo API (taginfo.openstreetmap.org, if any), and templates ("a satellite image of
...", "an aerial photo of ..."). Each text is embedded with a frozen open sentence-embedding model on CPU (MODELS:
BAAI/bge-small-en-v1.5 and sentence-transformers/all-MiniLM-L6-v2, Hugging Face); the concept embedding is the
normalised mean over its texts.
Targets: the concept's M5 probe direction at the level (P2). For the concepts of fold f (the concept "fold" field,
5 folds), mappings are fitted on the concepts of the other folds only:
  M9_lin  ridge regression text -> probe (lambda chosen by an inner 4-fold cosine), output normalised;
  M9_mlp  MLP 384 -> 256 -> 64 (ReLU), loss 1 - cos + InfoNCE (temperature 0.1) over the batch, Adam, weight decay;
  M9b     the M5 probe of the nearest training concept by text cosine ("an LLM picks a known concept + its probe").
Each held-out concept's vectors are searched exactly on the TEST tiles (atlascore.evaluate); the oracle is its own M5.
Outputs DATA/labels/texts.json + text-emb-<model>.npy, DATA/results/m9/l{L}/<concept>.json.
"""

import argparse
import json
import time

import numpy as np
import requests

from c10.atlascore import TOPK, Truth, concepts, evaluate, safe, tiles_of, write_result
from c10.common import DATA, fetch, log, upload

MODELS = {"bge": "BAAI/bge-small-en-v1.5", "minilm": "sentence-transformers/all-MiniLM-L6-v2"}
TEMPLATES = ("{n}", "a satellite image of {n}", "an aerial photo of {n}", "{n} seen from above")
LAB = DATA / "labels"


def readable(c: dict) -> str:
    if c["source"] == "osm":
        k, v = c["name"].split("=", 1)
        return f"{v.replace('_', ' ')} ({k.replace(':', ' ').replace('_', ' ')})"
    if c["source"] == "cdl":
        return f"{c['name']} (crop field)"
    if c["source"] == "nlcd":
        return f"{c['name']} (land cover)"
    if c["source"] == "eia":
        return f"{c['name']} power plant"
    return c["name"]


def taginfo(key: str, value: str) -> str:
    try:
        r = requests.get("https://taginfo.openstreetmap.org/api/4/tag/wiki_pages", params={"key": key, "value": value},
                         timeout=30, headers={"User-Agent": "earthgrep-research (atlas text bridge)"})
        r.raise_for_status()
        en = [d for d in r.json().get("data", []) if d.get("lang") == "en"]
        return (en[0].get("description") or "") if en else ""
    except (requests.RequestException, ValueError):
        return ""


def texts_step() -> None:
    from sentence_transformers import SentenceTransformer

    cs = concepts()
    tf = LAB / "texts.json"
    texts = json.loads(tf.read_text()) if tf.exists() or fetch("labels/texts.json", tf) else {}
    for c in cs:
        if c["id"] in texts:
            continue
        n = readable(c)
        desc = ""
        if c["source"] == "osm":
            desc = taginfo(*c["name"].split("=", 1))
            time.sleep(0.2)
        texts[c["id"]] = {"name": n, "description": desc,
                          "texts": [t.format(n=n) for t in TEMPLATES] + ([desc] if desc else [])}
    tf.write_text(json.dumps(texts, indent=1))
    upload(tf, "labels/texts.json")
    for tag, model in MODELS.items():
        m = SentenceTransformer(model, device="cpu")
        emb = []
        for c in cs:
            e = m.encode(texts[c["id"]]["texts"], normalize_embeddings=True)
            v = e.mean(0)
            emb.append(v / np.linalg.norm(v))
        np.save(LAB / f"text-emb-{tag}.npy", np.asarray(emb, np.float32))
        upload(LAB / f"text-emb-{tag}.npy", f"labels/text-emb-{tag}.npy")
    log("texts done", concepts=len(cs), with_description=sum(bool(t["description"]) for t in texts.values()))


def m5_probe(c: dict, level: int) -> np.ndarray | None:
    r = DATA / "results" / "p2" / f"l{level}" / f"{safe(c['id'])}.json"
    qm = r.with_suffix(".qmeta.json")
    if not qm.exists():
        return None
    meta = json.loads(qm.read_text())
    i = next((i for i, m in enumerate(meta) if m["method"] == "M5"), None)
    return None if i is None else np.load(r.with_suffix(".queries.npy"))[i].astype(np.float64)


def ridge(T: np.ndarray, P: np.ndarray, lam: float) -> np.ndarray:
    return np.linalg.solve(T.T @ T + lam * np.eye(T.shape[1]), T.T @ P)


def cos(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return (a * b).sum(1) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))


def fit_ridge(T: np.ndarray, P: np.ndarray) -> np.ndarray:
    folds = np.arange(len(T)) % 4
    best = None
    for lam in (0.01, 0.1, 1.0, 10.0):
        sc = np.mean([cos(T[folds == f] @ ridge(T[folds != f], P[folds != f], lam), P[folds == f]).mean() for f in range(4)])
        if best is None or sc > best[1]:
            best = (lam, sc)
    return ridge(T, P, best[0])


def fit_mlp(T: np.ndarray, P: np.ndarray, seed: int):
    import torch

    torch.manual_seed(seed)
    net = torch.nn.Sequential(torch.nn.Linear(T.shape[1], 256), torch.nn.ReLU(), torch.nn.Linear(256, P.shape[1]))
    opt = torch.optim.Adam(net.parameters(), lr=1e-3, weight_decay=1e-4)
    x = torch.tensor(T, dtype=torch.float32)
    y = torch.nn.functional.normalize(torch.tensor(P, dtype=torch.float32), dim=1)
    for _ in range(400):
        opt.zero_grad()
        out = torch.nn.functional.normalize(net(x), dim=1)
        logits = out @ y.T / 0.1
        loss = (1 - (out * y).sum(1)).mean() + torch.nn.functional.cross_entropy(logits, torch.arange(len(x)))
        loss.backward()
        opt.step()
    return lambda z: torch.nn.functional.normalize(net(torch.tensor(z, dtype=torch.float32)), dim=1).detach().numpy()


def m9_step(level: int) -> None:
    from c10.fastexact import search_level
    from c10.st import layer

    cs = concepts()
    probes = [m5_probe(c, level) for c in cs]
    have = np.array([p is not None for p in probes])
    P = np.zeros((len(cs), 64))
    P[have] = np.vstack([p for p in probes if p is not None])
    folds = np.array([c["fold"] for c in cs])
    meta, Q = [], []
    for tag in MODELS:
        E = np.load(LAB / f"text-emb-{tag}.npy").astype(np.float64)
        for f in range(5):
            tr = have & (folds != f)
            te = np.flatnonzero(have & (folds == f))
            if tr.sum() < 10 or not len(te):
                continue
            W = fit_ridge(E[tr], P[tr])
            mlp = fit_mlp(E[tr], P[tr], seed=f)
            lin = E[te] @ W
            lin /= np.linalg.norm(lin, axis=1, keepdims=True)
            mp = mlp(E[te])
            sim = E[te] @ E[tr].T
            nn = np.flatnonzero(tr)[sim.argmax(1)]
            for j, i in enumerate(te):
                for name, v in ((f"M9_lin_{tag}", lin[j]), (f"M9_mlp_{tag}", mp[j]), (f"M9b_{tag}", P[nn[j]])):
                    meta.append({"concept": cs[i]["id"], "method": name, "fold": f, "cos_to_M5": round(float(v @ P[i]), 4),
                                 "lookup_concept": cs[nn[j]]["id"] if name.startswith("M9b") else None})
                    Q.append(v / np.linalg.norm(v))
    ids, sc, st = search_level(level, tiles_of("test"), np.asarray(Q, np.float32), TOPK[level])
    lay = layer(level)
    by: dict[str, list] = {}
    truths: dict[str, Truth] = {}
    cmap = {c["id"]: c for c in cs}
    for j, m in enumerate(meta):
        c = cmap[m["concept"]]
        if c["id"] not in truths:
            truths[c["id"]] = Truth(c)
        by.setdefault(c["id"], []).append(m | evaluate(c, truths[c["id"]], level, ids[j], sc[j], lay))
    qarr = np.asarray(Q, np.float32)
    for cid, rows in by.items():
        out = write_result(level, "m9", cmap[cid], rows)
        upload(out, f"results/m9/l{level}/{out.name}")
        js = [j for j, m in enumerate(meta) if m["concept"] == cid]
        np.save(out.with_suffix(".queries.npy"), qarr[js])
        out.with_suffix(".qmeta.json").write_text(json.dumps([meta[j] for j in js]))
        for suf in (".queries.npy", ".qmeta.json"):
            upload(out.with_suffix(suf), f"results/m9/l{level}/{out.with_suffix(suf).name}")
    log("m9 done", level=level, queries=len(Q), gmac=st["gmac_per_s_wall"])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["texts", "m9"])
    p.add_argument("--level", type=int, default=40)
    args = p.parse_args()
    if args.what == "texts":
        texts_step()
    else:
        m9_step(args.level)


if __name__ == "__main__":
    main()
