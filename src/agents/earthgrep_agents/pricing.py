"""USD cost of Anthropic usage. Rates per million tokens from https://platform.claude.com/docs/en/about-claude/pricing
(fetched 20 Oct 2026): 5-minute cache writes; cache reads are 0.05x input on Sonnet 5.5, 0.1x on Haiku 4.5 and 5.5.
Haiku 5.5 has a second price tier above 100,000 prompt tokens (5x); vision prompts are ~1-2k tokens, so the lower
tier applies.
Web search: $10 per 1,000 searches; web fetch: tokens only. Unknown models are priced as Sonnet 5.5, so a fallback
model is never counted as free."""

from typing import Any

RATES: dict[str, dict[str, float]] = {
    "claude-sonnet-5-5": {"input": 2.0, "cache_write": 2.5, "cache_read": 0.10, "output": 10.0},
    "claude-haiku-5-5": {"input": 0.10, "cache_write": 0.125, "cache_read": 0.01, "output": 0.50},
    "claude-haiku-4-5": {"input": 1.0, "cache_write": 1.25, "cache_read": 0.10, "output": 5.0},
    "claude-opus-5-5": {"input": 4.0, "cache_write": 5.0, "cache_read": 0.20, "output": 20.0},
}
WEB_SEARCH_USD = 0.01


def rates(model: str) -> dict[str, float]:
    for name, r in RATES.items():
        if model.startswith(name):
            return r
    return RATES["claude-sonnet-5-5"]


def usage_tokens(usage: Any) -> dict[str, int]:
    """The billable counts of one response's `usage` (SDK object or dict)."""

    def g(obj: Any, key: str) -> int:
        v = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
        return int(v or 0)

    stu = usage.get("server_tool_use") if isinstance(usage, dict) else getattr(usage, "server_tool_use", None)
    return {
        "input": g(usage, "input_tokens"),
        "cache_write": g(usage, "cache_creation_input_tokens"),
        "cache_read": g(usage, "cache_read_input_tokens"),
        "output": g(usage, "output_tokens"),
        "web_search": g(stu, "web_search_requests") if stu else 0,
        "web_fetch": g(stu, "web_fetch_requests") if stu else 0,
    }


def cost_usd(model: str, tokens: dict[str, int]) -> float:
    r = rates(model)
    usd = sum(tokens.get(k, 0) * r[k] for k in ("input", "cache_write", "cache_read", "output")) / 1e6
    return usd + tokens.get("web_search", 0) * WEB_SEARCH_USD
