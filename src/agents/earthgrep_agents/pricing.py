"""Moved to earthgrep.pricing (the API books its own small Claude calls in the same ledger). Kept as an alias."""

from earthgrep.pricing import PRICE_VERSION, RATES, WEB_SEARCH_USD, cost_usd, rates, usage_tokens

__all__ = ["PRICE_VERSION", "RATES", "WEB_SEARCH_USD", "cost_usd", "rates", "usage_tokens"]
