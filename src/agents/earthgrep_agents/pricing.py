"""USD cost of Anthropic usage. Rates per million tokens from https://platform.claude.com/docs/en/about-claude/pricing
(fetched 20 Oct 2026, cache reads re-checked 28 Oct 2026): cache reads are 0.05x input on Sonnet 5.5, 0.1x on Haiku
4.5 and 5.5. Cache writes: 5-minute writes 1.25x input, 1-hour writes 2x input (`usage.cache_creation` splits them;
before 30 Oct 2026 every write was priced as 5-minute). Haiku 5.5 has a second price tier above 100,000 prompt tokens
(5x); vision prompts are ~1-2k tokens, so the lower tier applies.
Web search: $10 per 1,000 searches; web fetch: tokens only. Unknown models are priced as Sonnet 5.5, so a fallback
model is never counted as free. PRICE_VERSION goes into every ledger row (llm_calls.price_version)."""

from typing import Any

PRICE_VERSION = "2026-10-30"
RATES: dict[str, dict[str, float]] = {
    "claude-sonnet-5-5": {"input": 2.0, "cache_write": 2.5, "cache_write_1h": 4.0, "cache_read": 0.10, "output": 10.0},
    "claude-haiku-5-5": {
        "input": 0.10,
        "cache_write": 0.125,
        "cache_write_1h": 0.20,
        "cache_read": 0.01,
        "output": 0.50,
    },
    "claude-haiku-4-5": {"input": 1.0, "cache_write": 1.25, "cache_write_1h": 2.0, "cache_read": 0.10, "output": 5.0},
    "claude-opus-5-5": {"input": 4.0, "cache_write": 5.0, "cache_write_1h": 8.0, "cache_read": 0.20, "output": 20.0},
}
WEB_SEARCH_USD = 0.01


def rates(model: str) -> dict[str, float]:
    for name, r in RATES.items():
        if model.startswith(name):
            return r
    return RATES["claude-sonnet-5-5"]


def _g(obj: Any, key: str) -> int:
    v = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
    return int(v or 0)


def _sub(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def usage_tokens(usage: Any) -> dict[str, int]:
    """The billable counts of one response's `usage` (SDK object or dict). `cache_write` is every cache write;
    `cache_write_1h` the part of it written with the 1-hour TTL."""
    stu = _sub(usage, "server_tool_use")
    cc = _sub(usage, "cache_creation")
    return {
        "input": _g(usage, "input_tokens"),
        "cache_write": _g(usage, "cache_creation_input_tokens"),
        "cache_write_1h": _g(cc, "ephemeral_1h_input_tokens") if cc else 0,
        "cache_read": _g(usage, "cache_read_input_tokens"),
        "output": _g(usage, "output_tokens"),
        "web_search": _g(stu, "web_search_requests") if stu else 0,
        "web_fetch": _g(stu, "web_fetch_requests") if stu else 0,
    }


def cost_usd(model: str, tokens: dict[str, int]) -> float:
    r = rates(model)
    w1h = min(tokens.get("cache_write_1h", 0), tokens.get("cache_write", 0))
    usd = (
        tokens.get("input", 0) * r["input"]
        + (tokens.get("cache_write", 0) - w1h) * r["cache_write"]
        + w1h * r["cache_write_1h"]
        + tokens.get("cache_read", 0) * r["cache_read"]
        + tokens.get("output", 0) * r["output"]
    ) / 1e6
    return usd + tokens.get("web_search", 0) * WEB_SEARCH_USD
