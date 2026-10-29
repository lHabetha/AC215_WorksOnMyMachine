"""Imagery-check speed benchmark: chips/s, Haiku calls/s and end-to-end checks/s through the production code.

Runs inside the dev stack's agents container on an App VM (README.md), so it uses the same image, settings and
network as tool_inspect_places (src/agents/earthgrep_agents/harness.py): earthgrep_tools.imagery_chip and the router
(sources.py) for chips, the harness's vision prompt and parameters for Haiku. Prints one JSON line per run.

    python bench.py points --n 1200 --seed 1 > points.json            # NAIP points (+ the index items they need)
    python bench.py chips --source naip --size 400 --conc 8 --n 100 --points points.json --offset 0
    python bench.py chips --source naip --href-map aws.json ...        # same chips from another copy of the COGs
    python bench.py haiku --conc 16 --n 48 --points points.json        # real chips, raw API calls, no retries
    python bench.py limits                                             # rate-limit headers of each API key
    python bench.py e2e --chip-conc 8 --llm-conc 16 --n 100 --points points.json

Chip caches: the tools cache is in memory (redis_url=None), and every run uses its own slice of the points
(--offset), so no chip is served from a cache. Secrets: the API keys come from the container's environment and are
never printed; rate-limit headers are not secret.
"""

import argparse
import asyncio
import base64
import json
import os
import random
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

BAVARIA = (10.0, 47.8, 12.8, 49.9)  # lon/lat box well inside DE-BY (de_by WMS)


def run_id(kind: str) -> str:
    return f"imgbench-{kind}-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{uuid.uuid4().hex[:4]}"


def cpu_sample() -> tuple[float, float]:
    """(busy, total) jiffies of the whole VM (/proc/stat is the host's in a container)."""
    f = Path("/proc/stat").read_text().splitlines()[0].split()[1:]
    v = [float(x) for x in f]
    idle = v[3] + v[4]
    return sum(v) - idle, sum(v)


def pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(q * len(s)))], 3)


def settings(**over: Any) -> Any:
    from earthgrep_tools.settings import ToolSettings

    return ToolSettings(redis_url=None, **over)


def use_href_map(path: str | None) -> str:
    """Point the NAIP index's hrefs at another copy of the COGs ({item id: url}); returns the index name."""
    from earthgrep_tools import naip

    s = settings()
    idx = naip.load_index(s.naip_index_uri, s.naip_index_path, s.naip_index_dir)
    if not path:
        return idx.name
    import pyarrow as pa

    hmap = json.loads(Path(path).read_text())
    t = idx.table
    hrefs = [hmap.get(i, h) for i, h in zip(t["id"].to_pylist(), t["href"].to_pylist(), strict=True)]
    t = t.set_column(t.schema.get_field_index("href"), "href", pa.array(hrefs, pa.string()))
    keep = [i for i, i_id in enumerate(t["id"].to_pylist()) if i_id in hmap]  # only mapped items: no silent Azure
    naip._index = naip.NaipIndex(t.take(keep), name=f"{idx.name}-alt")
    os.environ.setdefault("CPL_VSIL_CURL_USE_HEAD", "NO")  # presigned GET URLs refuse HEAD
    return naip._index.name


def points_naip(n: int, seed: int) -> list[dict[str, Any]]:
    """n random points inside NAIP items (newest per quarter quad since naip_since), with the items under a 400 m and
    a 2 km chip there."""
    from earthgrep_tools import naip
    from earthgrep_tools.imagery import chip_square

    s = settings()
    idx = naip.load_index(s.naip_index_uri, s.naip_index_path, s.naip_index_dir)
    b = idx._b
    rng = random.Random(seed)
    out = []
    while len(out) < n:
        r = rng.randrange(len(b))
        w, so, e, no = b[r]
        lon, lat = rng.uniform(w, e), rng.uniform(so, no)
        items = {it.id: it.href for size in (400, 2000) for it in idx.lookup(chip_square(lon, lat, size)[1])}
        out.append({"lon": round(lon, 6), "lat": round(lat, 6), "items": items})
    return out


def points_box(box: tuple[float, float, float, float], n: int, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    return [{"lon": rng.uniform(box[0], box[2]), "lat": rng.uniform(box[1], box[3])} for _ in range(n)]


async def chips(a: argparse.Namespace) -> dict[str, Any]:
    if a.jpeg:
        jpeg_chips(a.jpeg)
    from earthgrep_tools import ogc, sources
    from earthgrep_tools.context import ToolContext
    from earthgrep_tools.imagery import imagery_chip

    over: dict[str, Any] = {"imagery_sources": a.source}
    if a.read_threads:
        over["naip_read_threads"] = a.read_threads
        from earthgrep_tools import naip

        naip._pool = None  # the GDAL pool is per process: rebuild it at the new size
    index = use_href_map(a.href_map) if a.source == "naip" else ""
    if a.ortho_conc and a.source in sources.SOURCES and a.source.startswith("de_"):
        o = next(o for o in ogc.ORTHO_SOURCES if o.name == a.source)
        sources.SOURCES[a.source] = sources._ortho(replace(o, max_concurrency=a.ortho_conc))
    if a.source == "naip" or a.source == "sentinel2":
        pts = json.loads(Path(a.points).read_text())[a.offset : a.offset + a.n]
    else:
        pts = points_box(BAVARIA, a.n, a.offset + 7)
    ctx = ToolContext(settings(**over))
    sem = asyncio.Semaphore(a.conc)
    lat_s: list[float] = []
    res = {"ok": 0, "partial": 0, "none": 0, "errors": 0, "fallback": 0, "multi_item": 0}
    first_errors: list[str] = []

    async def one(p: dict[str, Any]) -> None:
        async with sem:
            t = time.monotonic()
            try:
                c = await imagery_chip(p["lon"], p["lat"], a.size, a.px, ctx=ctx)
            except Exception as e:
                res["errors"] += 1
                if len(first_errors) < 3:
                    first_errors.append(f"{type(e).__name__}: {e}"[:200])
                return
            lat_s.append(time.monotonic() - t)
            if not c.ok:
                res["none"] += 1
            elif c.coverage < 0.9:
                res["partial"] += 1
            else:
                res["ok"] += 1
            res["fallback"] += int(c.ok and c.source != a.source)
            res["multi_item"] += int(len(c.items or []) > 1)

    c0, p0, t0 = cpu_sample(), os.times(), time.monotonic()
    await asyncio.gather(*(one(p) for p in pts))
    wall = time.monotonic() - t0
    c1, p1 = cpu_sample(), os.times()
    await ctx.aclose()
    return {
        "run_id": run_id("chips"),
        "jpeg": a.jpeg,
        "source": a.source,
        "copy": "alt" if a.href_map else "default",
        "index": index,
        "size_m": a.size,
        "px": a.px,
        "conc": a.conc,
        "read_threads": a.read_threads or settings().naip_read_threads,
        "n": len(pts),
        "wall_s": round(wall, 2),
        "chips_per_s": round(len(lat_s) / wall, 2),
        "p50_s": pct(lat_s, 0.5),
        "p95_s": pct(lat_s, 0.95),
        "max_s": pct(lat_s, 1.0),
        "vm_cpu_pct": round(100 * (c1[0] - c0[0]) / max(c1[1] - c0[1], 1), 1),
        "proc_cpu_s": round((p1.user + p1.system) - (p0.user + p0.system), 2),
        **res,
        "first_errors": first_errors,
    }


def media_type(img: bytes) -> str:
    return "image/jpeg" if img[:3] == b"\xff\xd8\xff" else "image/png"


def jpeg_chips(quality: int) -> None:
    """Make the chip code's PNG encode write JPEG instead (a what-if for --jpeg; the bytes stay in png_bytes)."""
    from PIL import Image

    save = Image.Image.save

    def as_jpeg(self: Any, fp: Any, format: str | None = None, **kw: Any) -> Any:  # noqa: A002
        if format == "PNG" and self.mode == "RGB":
            return save(self, fp, format="JPEG", quality=quality)
        return save(self, fp, format=format, **kw)

    Image.Image.save = as_jpeg


def vision_params(png: bytes, lon: float, lat: float, model: str) -> dict[str, Any]:
    """Exactly what harness._vision sends for a search result."""
    from earthgrep_agents import prompts

    data = base64.b64encode(png).decode()
    return dict(
        model=model,
        max_tokens=200,
        system=prompts.VISION_SYSTEM,
        thinking={"type": "disabled"},
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": media_type(png), "data": data}},
                    {
                        "type": "text",
                        "text": f"Place: search result r1 at ({lon:.5f}, {lat:.5f}).\n"
                        "Image: 400 m wide, NAIP aerial photo, ~0.8 m per pixel.\n"
                        "Question: Is there a solar farm here?",
                    },
                ],
            }
        ],
    )


RL_HEADERS = (
    "anthropic-ratelimit-requests-limit",
    "anthropic-ratelimit-requests-remaining",
    "anthropic-ratelimit-input-tokens-limit",
    "anthropic-ratelimit-input-tokens-remaining",
    "anthropic-ratelimit-output-tokens-limit",
    "anthropic-ratelimit-output-tokens-remaining",
    "anthropic-ratelimit-tokens-limit",
    "anthropic-ratelimit-tokens-remaining",
    "retry-after",
)


def keys() -> list[tuple[str, str]]:
    return [(n, os.environ[n]) for n in ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY_FALLBACK") if os.environ.get(n)]


async def sample_chips(pts: list[dict[str, Any]], k: int) -> list[tuple[bytes, float, float]]:
    from earthgrep_tools.context import ToolContext
    from earthgrep_tools.imagery import imagery_chip

    ctx = ToolContext(settings(imagery_sources="naip"))
    sem = asyncio.Semaphore(8)

    async def one(p: dict[str, Any]) -> tuple[bytes, float, float] | None:
        async with sem:
            c = await imagery_chip(p["lon"], p["lat"], 400, 512, ctx=ctx)
            return (c.png_bytes, p["lon"], p["lat"]) if c.ok and c.png_bytes else None

    got = [g for g in await asyncio.gather(*(one(p) for p in pts[:k])) if g]
    await ctx.aclose()
    return got


async def call(client: Any, params: dict[str, Any]) -> tuple[Any, dict[str, str], float, int]:
    """One vision call with the SDK's retries off: (response or None, rate-limit headers, seconds, 429s seen). A 429
    waits retry-after (or 2 s) and is retried up to 4 times, like the SDK would."""
    import anthropic

    n429 = 0
    t = time.monotonic()
    for _ in range(5):
        try:
            raw = await client.beta.messages.with_raw_response.create(**params)
            hdr = {h: raw.headers.get(h) for h in RL_HEADERS if raw.headers.get(h) is not None}
            return await raw.parse(), hdr, time.monotonic() - t, n429
        except anthropic.RateLimitError as e:
            n429 += 1
            await asyncio.sleep(float(e.response.headers.get("retry-after") or 2))
    return None, {}, time.monotonic() - t, n429


async def haiku(a: argparse.Namespace) -> list[dict[str, Any]]:
    import anthropic
    from earthgrep_agents.pricing import cost_usd, usage_tokens

    pts = json.loads(Path(a.points).read_text())[a.offset : a.offset + a.chips]
    imgs = await sample_chips(pts, a.chips)
    model = a.model
    out = []
    for conc in a.conc_list:
        name, key = keys()[a.key]
        client = anthropic.AsyncAnthropic(api_key=key, max_retries=0, timeout=120.0)
        sem = asyncio.Semaphore(conc)
        lat_s: list[float] = []
        tok = {"input": 0, "output": 0}
        stats = {"n429": 0, "failed": 0, "usd": 0.0}
        last_hdr: dict[str, str] = {}
        min_rem: dict[str, int] = {}

        async def one(i: int) -> None:
            png, lon, lat = imgs[i % len(imgs)]
            async with sem:
                resp, hdr, dt, n429 = await call(client, vision_params(png, lon, lat, model))
            stats["n429"] += n429
            if resp is None:
                stats["failed"] += 1
                return
            lat_s.append(dt)
            u = usage_tokens(resp.usage)
            tok["input"] += u["input"]
            tok["output"] += u["output"]
            stats["usd"] += cost_usd(getattr(resp, "model", model), u)
            last_hdr.update(hdr)
            for h, v in hdr.items():
                if h.endswith("-remaining") and v.isdigit():
                    min_rem[h] = min(min_rem.get(h, 1 << 62), int(v))

        n = a.n or 3 * conc
        t0 = time.monotonic()
        await asyncio.gather(*(one(i) for i in range(n)))
        wall = time.monotonic() - t0
        await client.close()
        out.append(
            {
                "run_id": run_id("haiku"),
                "key": name,
                "model": model,
                "conc": conc,
                "n": n,
                "ok": len(lat_s),
                "failed": stats["failed"],
                "http_429": stats["n429"],
                "wall_s": round(wall, 2),
                "calls_per_s": round(len(lat_s) / wall, 2),
                "p50_s": pct(lat_s, 0.5),
                "p95_s": pct(lat_s, 0.95),
                "max_s": pct(lat_s, 1.0),
                "input_tokens_per_call": round(tok["input"] / max(len(lat_s), 1)),
                "output_tokens_per_call": round(tok["output"] / max(len(lat_s), 1)),
                "usd": round(stats["usd"], 4),
                "limits": {h: v for h, v in last_hdr.items() if h.endswith("-limit")},
                "min_remaining": min_rem,
            }
        )
        await asyncio.sleep(a.pause)
    return out


async def limits(a: argparse.Namespace) -> list[dict[str, Any]]:
    """One tiny text call per key: the rate-limit headers (the key itself is never printed)."""
    import anthropic

    out = []
    for name, key in keys():
        client = anthropic.AsyncAnthropic(api_key=key, max_retries=0, timeout=60.0)
        try:
            raw = await client.beta.messages.with_raw_response.create(
                model=a.model, max_tokens=5, messages=[{"role": "user", "content": "Say ok."}]
            )
            hdr = {h: raw.headers.get(h) for h in RL_HEADERS if raw.headers.get(h) is not None}
            out.append({"key": name, "status": raw.http_response.status_code, "model": a.model, **hdr})
        except anthropic.APIStatusError as e:
            out.append({"key": name, "status": e.status_code, "error": str(e)[:200]})
        await client.close()
    return out


async def e2e(a: argparse.Namespace) -> dict[str, Any]:
    """tool_inspect_places' loop: a chip semaphore released before the vision call, a separate LLM semaphore."""
    if a.jpeg:
        jpeg_chips(a.jpeg)
    import anthropic
    from earthgrep_agents.pricing import cost_usd, usage_tokens
    from earthgrep_tools.context import ToolContext
    from earthgrep_tools.imagery import imagery_chip

    if a.read_threads:
        from earthgrep_tools import naip

        naip._pool = None
    over: dict[str, Any] = {"imagery_sources": "naip,ortho,cbers4a,sentinel2"}
    if a.read_threads:
        over["naip_read_threads"] = a.read_threads
    index = use_href_map(a.href_map)
    pts = json.loads(Path(a.points).read_text())[a.offset : a.offset + a.n]
    ctx = ToolContext(settings(**over))
    client = anthropic.AsyncAnthropic(api_key=keys()[a.key][1], max_retries=0, timeout=120.0)
    chip_sem, llm_sem = asyncio.Semaphore(a.chip_conc), asyncio.Semaphore(a.llm_conc)
    st = {"checked": 0, "no_chip": 0, "llm_failed": 0, "n429": 0, "usd": 0.0}
    chip_s: list[float] = []
    llm_s: list[float] = []

    async def one(p: dict[str, Any]) -> None:
        t = time.monotonic()
        try:
            async with chip_sem:
                c = await imagery_chip(p["lon"], p["lat"], a.size, 512, ctx=ctx)
        except Exception:
            st["no_chip"] += 1
            return
        chip_s.append(time.monotonic() - t)
        if not c.ok or not c.png_bytes:
            st["no_chip"] += 1
            return
        async with llm_sem:
            resp, _, dt, n429 = await call(client, vision_params(c.png_bytes, p["lon"], p["lat"], a.model))
        st["n429"] += n429
        if resp is None:
            st["llm_failed"] += 1
            return
        llm_s.append(dt)
        st["checked"] += 1
        st["usd"] += cost_usd(getattr(resp, "model", a.model), usage_tokens(resp.usage))

    c0, t0 = cpu_sample(), time.monotonic()
    await asyncio.gather(*(one(p) for p in pts))
    wall = time.monotonic() - t0
    c1 = cpu_sample()
    await ctx.aclose()
    await client.close()
    return {
        "run_id": run_id("e2e"),
        "jpeg": a.jpeg,
        "index": index,
        "size_m": a.size,
        "chip_conc": a.chip_conc,
        "llm_conc": a.llm_conc,
        "read_threads": a.read_threads or settings().naip_read_threads,
        "n": len(pts),
        **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in st.items()},
        "wall_s": round(wall, 2),
        "checks_per_s": round(st["checked"] / wall, 2),
        "chip_p50_s": pct(chip_s, 0.5),
        "chip_p95_s": pct(chip_s, 0.95),
        "llm_p50_s": pct(llm_s, 0.5),
        "llm_p95_s": pct(llm_s, 0.95),
        "vm_cpu_pct": round(100 * (c1[0] - c0[0]) / max(c1[1] - c0[1], 1), 1),
    }


def _timed(stats: dict[str, list[float]], name: str, fn: Any) -> Any:
    """fn wrapped to record (wall s, CPU s of the calling thread) per call under stats[name]."""

    def wrap(*args: Any, **kw: Any) -> Any:
        w, c = time.monotonic(), time.thread_time()
        try:
            return fn(*args, **kw)
        finally:
            stats.setdefault(name, []).extend([time.monotonic() - w, time.thread_time() - c])

    return wrap


async def breakdown(a: argparse.Namespace) -> dict[str, Any]:
    """Where a NAIP chip's time and CPU go: the whole read_rgba (open + range reads + JPEG/deflate decode + warp), the
    warp alone (rasterio reproject) and the PNG encode, summed over a run at --conc."""
    import rasterio.warp
    from earthgrep_tools import naip
    from PIL import Image

    stats: dict[str, list[float]] = {}
    naip.read_rgba = _timed(stats, "read_rgba", naip.read_rgba)
    rasterio.warp.reproject = _timed(stats, "reproject", rasterio.warp.reproject)
    Image.Image.save = _timed(stats, "png_encode", Image.Image.save)
    a.source, a.href_map, a.ortho_conc = "naip", None, 0
    run = await chips(a)
    out = {"run_id": run["run_id"].replace("chips", "breakdown"), "conc": a.conc, "size_m": a.size, "n": run["n"]}
    out |= {k: run[k] for k in ("chips_per_s", "proc_cpu_s", "vm_cpu_pct")}
    for k, v in stats.items():
        out[k] = {"calls": len(v) // 2, "wall_s": round(sum(v[0::2]), 2), "cpu_s": round(sum(v[1::2]), 2)}
    return out


async def encode(a: argparse.Namespace) -> dict[str, Any]:
    """CPU time and size of the chip encodings Haiku accepts, on real 512 px NAIP chips."""
    import io

    import numpy as np
    from PIL import Image

    pts = json.loads(Path(a.points).read_text())[a.offset : a.offset + a.n]
    imgs = [np.asarray(Image.open(io.BytesIO(png)).convert("RGB")) for png, _, _ in await sample_chips(pts, a.n)]
    out: dict[str, Any] = {"run_id": run_id("encode"), "chips": len(imgs)}
    for name, kw in {
        "png6": {"format": "PNG"},  # what imagery.py does today (PIL default compress_level 6)
        "png1": {"format": "PNG", "compress_level": 1},
        "jpeg90": {"format": "JPEG", "quality": 90},
        "jpeg85": {"format": "JPEG", "quality": 85},
        "webp85": {"format": "WEBP", "quality": 85},
    }.items():
        cpu, size = 0.0, 0
        for im in imgs:
            buf = io.BytesIO()
            c = time.process_time()
            Image.fromarray(im, "RGB").save(buf, **kw)
            cpu += time.process_time() - c
            size += buf.tell()
        out[name] = {"ms_per_chip": round(1000 * cpu / len(imgs), 1), "kb_per_chip": round(size / 1024 / len(imgs))}
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("points")
    pp.add_argument("--n", type=int, default=1200)
    pp.add_argument("--seed", type=int, default=1)
    for name in ("chips", "e2e", "haiku", "breakdown", "encode"):
        c = sub.add_parser(name)
        c.add_argument("--points", default="points.json")
        c.add_argument("--offset", type=int, default=0)
        c.add_argument("--n", type=int, default=100)
        c.add_argument("--size", type=int, default=400)
        c.add_argument("--px", type=int, default=512)
        c.add_argument("--href-map")
        c.add_argument("--read-threads", type=int, default=0)
        c.add_argument("--model", default="claude-haiku-5-5")
        c.add_argument("--key", type=int, default=0)
        c.add_argument("--jpeg", type=int, default=0)  # > 0: chips as JPEG of this quality instead of PNG  # 0 = ANTHROPIC_API_KEY, 1 = ANTHROPIC_API_KEY_FALLBACK
    sub.choices["chips"].add_argument("--source", default="naip")
    sub.choices["chips"].add_argument("--conc", type=int, default=8)
    sub.choices["chips"].add_argument("--ortho-conc", type=int, default=0)
    sub.choices["breakdown"].add_argument("--conc", type=int, default=8)
    sub.choices["haiku"].add_argument("--conc-list", type=lambda s: [int(x) for x in s.split(",")], default=[16])
    sub.choices["haiku"].add_argument("--chips", type=int, default=24)
    sub.choices["haiku"].add_argument("--pause", type=float, default=20)
    sub.choices["e2e"].add_argument("--chip-conc", type=int, default=8)
    sub.choices["e2e"].add_argument("--llm-conc", type=int, default=16)
    lp = sub.add_parser("limits")
    lp.add_argument("--model", default="claude-haiku-5-5")
    a = p.parse_args()
    if a.cmd == "points":
        json.dump(points_naip(a.n, a.seed), sys.stdout)
        return
    if a.cmd == "haiku" and a.n == 100:
        a.n = 0  # default: 3 x concurrency calls per level
    fn = {"chips": chips, "haiku": haiku, "limits": limits, "e2e": e2e, "breakdown": breakdown, "encode": encode}[a.cmd]
    res = asyncio.run(fn(a))
    for r in res if isinstance(res, list) else [res]:
        print(json.dumps(r), flush=True)


if __name__ == "__main__":
    main()
