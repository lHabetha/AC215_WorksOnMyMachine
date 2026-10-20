"""Contract-shaped fakes for tests and for `make up` without keys or real data (EARTHGREP_FAKES=1):

- `ScriptedLLM`: answers like the orchestrator would, following the pipeline (plan -> OSM -> inspect -> seed vector
  -> search -> inspect -> finish) from the tool results it has seen; vision calls get a deterministic verdict;
- `ReplayLLM`: replays recorded responses (tests/fixtures/*.json) in order;
- `FakeTools`, `FakeSearch`: deterministic places, chips, vectors and sites inside the requested state.

Nothing here touches the network. Fake sites are clearly fake (ids, names); never show them as real places."""

import contextlib
import hashlib
import json
import re
import struct
import zlib
from typing import Any

import numpy as np
from anthropic.types.beta import BetaMessage

from earthgrep.regions import us_states
from earthgrep_agents.backends import ChipUnavailable

STATES = {r["id"]: r for r in us_states()}
FAKE_BUILD = "fake-build"


def _h(*parts: object) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def tiny_png(seed: int, size: int = 16) -> bytes:
    """A valid grey PNG (no Pillow needed)."""
    shade = 80 + seed % 120
    raw = b"".join(b"\x00" + bytes([shade]) * size for _ in range(size))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def message(content: list[dict], stop_reason: str, model: str, usage: dict | None = None) -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": f"msg_fake_{_h(json.dumps(content, sort_keys=True)) % 10**9}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": usage or {"input_tokens": 1500, "output_tokens": 300, "cache_read_input_tokens": 4000},
        }
    )


def snapshot(params: dict[str, Any]) -> dict[str, Any]:
    """A copy of the request as it was sent (the harness keeps appending to the same messages list)."""
    msgs = [
        m | {"content": list(m["content"])} if isinstance(m["content"], list) else dict(m) for m in params["messages"]
    ]
    return params | {"messages": msgs}


def _get(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _results_by_tool(messages: list[dict]) -> dict[str, list[Any]]:
    """tool name -> parsed JSON results so far, oldest first."""
    names: dict[str, str] = {}
    out: dict[str, list[Any]] = {}
    for m in messages:
        content = m["content"] if isinstance(m["content"], list) else []
        for b in content:
            if _get(b, "type") == "tool_use":
                names[_get(b, "id")] = _get(b, "name")
            elif _get(b, "type") == "tool_result" and not _get(b, "is_error"):
                c = _get(b, "content")
                with contextlib.suppress(TypeError, ValueError):
                    out.setdefault(names.get(_get(b, "tool_use_id"), "?"), []).append(json.loads(c))
    return out


class ScriptedLLM:
    """A rule-following stand-in for the orchestrator and the vision checker. Records every call in `.calls`."""

    def __init__(self, vision_model: str = "claude-haiku-5-5", no_rate: int = 8) -> None:
        self.vision_model, self.no_rate = vision_model, no_rate
        self.calls: list[dict[str, Any]] = []

    async def create(self, **params: Any) -> BetaMessage:
        params.pop("_fallbacks", None)
        self.calls.append(snapshot(params))
        model = params["model"]
        if "tools" not in params:  # vision check
            text = json.dumps(params["messages"][0]["content"][-1]["text"])
            r = _h(text) % 100
            v = "no" if r < self.no_rate else ("unsure" if r < self.no_rate + 6 else "yes")
            body = {"verdict": v, "confidence": 0.85 if v == "yes" else 0.6, "reason": f"fake check: {v}"}
            usage = {"input_tokens": 1100, "output_tokens": 40}
            return message([{"type": "text", "text": json.dumps(body)}], "end_turn", model, usage)
        return self._orchestrate(params["messages"], model)

    def _orchestrate(self, messages: list[dict], model: str) -> BetaMessage:
        query = re.sub(r"</?user_query>", "", messages[0]["content"]).strip().splitlines()[0]
        res = _results_by_tool(messages)
        turn = sum(1 for m in messages if m["role"] == "assistant")
        question = "Is there a golf course in this image?"

        def call(name: str, inp: dict) -> dict:
            return {"type": "tool_use", "id": f"toolu_{turn}_{name}", "name": name, "input": inp}

        if turn == 0:
            state = next((sid for sid, s in STATES.items() if s["name"].lower() in query.lower()), "US")
            label = query.split(" in ")[0].strip().capitalize() or "Place"
            plan = {
                "concept": re.sub(r"\W+", "_", label.lower()).strip("_"),
                "concept_label": label,
                "regions": [state],
                "k": 20,
                "approach": "Mapped examples from OpenStreetMap, checked with aerial imagery.",
                "typical_size_m": 1000,
            }
            osm = {"tags": ["leisure=golf_course"], "region": state if state != "US" else "US-MA", "limit": 15}
            return message(
                [
                    {"type": "text", "text": "Looking for examples."},
                    call("set_plan", plan),
                    call("find_osm_places", osm),
                ],
                "tool_use",
                model,
            )
        if "inspect_places" not in res:
            ids = [p["id"] for p in res["find_osm_places"][-1]["places"]][:15]
            return message([call("inspect_places", {"places": ids, "question": question})], "tool_use", model)
        if "seed_vector" not in res:
            yes = [v["id"] for v in res["inspect_places"][-1]["verdicts"] if v["verdict"] == "yes"]
            return message([call("seed_vector", {"seed_ids": yes})], "tool_use", model)
        if "similarity_search" not in res:
            return message([call("similarity_search", {})], "tool_use", model)
        if len(res["inspect_places"]) < 2:
            ids = [s["id"] for s in res["similarity_search"][-1]["sites"]][:10]
            return message([call("inspect_places", {"places": ids, "question": question})], "tool_use", model)
        checked = res["inspect_places"][-1]["verdicts"]
        keep = [{"site_id": v["id"]} for v in checked if v["verdict"] != "no"]
        n_yes = sum(v["verdict"] == "yes" for v in checked)
        summary = f"Found {len(keep)} candidate sites; {n_yes} look right in the aerial images. (Fake run.)"
        return message([call("finish", {"sites": keep, "summary": summary})], "tool_use", model)


class ReplayLLM:
    """Replays recorded responses: `responses` is a list of BetaMessage dicts, consumed in call order."""

    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **params: Any) -> BetaMessage:
        params.pop("_fallbacks", None)
        self.calls.append(snapshot(params))
        if not self.responses:
            raise AssertionError("ReplayLLM: no recorded response left")
        return BetaMessage.model_validate(self.responses.pop(0))


class FakeTools:
    stores_chips = False  # the harness keeps fake chips in Redis itself (chip:{id}), where the API also looks

    def __init__(self, fail_chips: bool = False) -> None:
        self.fail_chips = fail_chips
        self.chips = 0
        self.chip_requests: list[tuple[float, float, int]] = []  # (lon, lat, size_m) of every chip asked for

    async def osm_find(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> dict:
        w, s, e, n = bbox or STATES.get(region or "US-MA", STATES["US-MA"])["bbox"]
        rng = np.random.default_rng(_h(tags, region, bbox) % 2**32)
        out = []
        for i in range(min(limit, 15)):
            lon, lat = float(rng.uniform(w, e)), float(rng.uniform(s, n))
            d = 0.004
            ring = [[lon - d, lat - d], [lon + d, lat - d], [lon + d, lat + d], [lon - d, lat + d], [lon - d, lat - d]]
            polygon = i % 4 != 3
            out.append(
                {
                    "osm_id": f"way/{9000000 + _h(lon, lat) % 1000000}",
                    "name": f"Fake place {i + 1}",
                    "tags": {t.split("=")[0]: t.split("=")[-1] for t in tags},
                    "lon": lon,
                    "lat": lat,
                    "kind": "polygon" if polygon else "point",
                    "geometry": {"type": "Polygon", "coordinates": [ring]} if polygon else None,
                    "area_m2": 600_000.0 if polygon else None,
                }
            )
        summary = f"Found {len(out)} fake places ({', '.join(tags)})"
        return {"places": out, "total": len(out), "sampled": False, "complete": True, "notes": [], "summary": summary}

    async def geocode(self, text: str) -> dict | None:
        st = next((s for s in STATES.values() if s["name"].lower() in text.lower()), None)
        if st is None:
            return None
        w, s, e, n = st["bbox"]
        return {"name": st["name"], "lon": (w + e) / 2, "lat": (s + n) / 2, "bbox": st["bbox"], "region_id": st["id"]}

    async def wikidata_search(self, text: str, limit: int) -> list[dict]:
        return [{"qid": f"Q{_h(text) % 10**6}", "label": f"Fake {text}", "lon": -71.1, "lat": 42.3}][:limit]

    async def wikidata_sparql(self, query: str) -> list[dict]:
        return []

    async def imagery_chip(self, lon: float, lat: float, size_m: int, px: int) -> dict:
        if self.fail_chips:
            raise ChipUnavailable("no NAIP imagery here (fake)")
        self.chips += 1
        self.chip_requests.append((lon, lat, size_m))
        seed = _h(round(lon, 5), round(lat, 5), size_m)
        return {
            "chip_id": f"fake{seed % 16**10:010x}",
            "png_bytes": tiny_png(seed),
            "source": "fake",
            "captured": "2023-07-01",
            "attribution": "fake imagery",
            "gsd_m": size_m / px,
        }


class FakeSearch:
    def __init__(self, invalid_every: int = 7, loaded: bool = True) -> None:
        self.invalid_every, self.loaded = invalid_every, loaded
        self.calls: list[tuple[str, dict]] = []
        self.base = np.random.default_rng(1).normal(size=64)

    async def health(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.loaded else "loading",
            "layer": "l40-2024",
            "build_id": FAKE_BUILD,
            "loaded": self.loaded,
        }

    def _vec(self, key: str) -> list[float]:
        v = self.base + 0.6 * np.random.default_rng(_h(key) % 2**32).normal(size=64)
        return [float(x) for x in v / np.linalg.norm(v)]

    async def vectors(self, points: list[dict], polygons: list[dict], max_cells_per_polygon: int) -> dict[str, Any]:
        self.calls.append(("vectors", {"points": points, "polygons": polygons}))
        items = []
        for it in [*points, *polygons]:
            valid = _h(it["id"]) % self.invalid_every != 0
            lon = it.get("lon", 0.0)
            lat = it.get("lat", 0.0)
            items.append(
                {
                    "id": it["id"],
                    "lon": lon,
                    "lat": lat,
                    "n_cells": 25 if "geometry" in it else 1,
                    "vector": self._vec(it["id"]) if valid else None,
                    "valid": valid,
                }
            )
        return {"items": items, "layer": "l40-2024"}

    async def search(
        self, vector: list[float], regions: list[str], k_sites: int, exclude: list, merge_m: float | None = None
    ) -> dict[str, Any]:
        self.calls.append(("search", {"regions": regions, "k_sites": k_sites, "exclude": exclude, "merge_m": merge_m}))
        rng = np.random.default_rng(_h(regions, k_sites) % 2**32)
        sites = []
        for i in range(k_sites):
            st = STATES[regions[i % len(regions)]] if regions != ["US"] else list(STATES.values())[i % len(STATES)]
            w, s, e, n = st["bbox"]
            lon, lat = float(rng.uniform(w, e)), float(rng.uniform(s, n))
            cells = int(rng.integers(3, 300))
            sites.append(
                {
                    "site_id": f"fake-{i}",
                    "lon": lon,
                    "lat": lat,
                    "similarity": round(0.92 - 0.004 * i, 4),
                    "cell_count": cells,
                    "area_m2": cells * 1600.0,
                    "region": st["id"],
                    "bbox": [lon - 0.003, lat - 0.002, lon + 0.003, lat + 0.002],
                }
            )
        stats = {
            "mode": "clusters",
            "regions": regions,
            "clusters_probed": 40,
            "cells_scanned": 655360,
            "bytes_read": 42_000_000,
            "ms": 120,
        }
        return {"sites": sites, "stats": stats}
