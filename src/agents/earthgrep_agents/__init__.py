"""Agent workers: the orchestrator harness (Claude + tools + search) that answers one query job from the Redis queue.
LLMs never touch the vector layers: they choose seeds and judge images; the search service does the vector math."""
