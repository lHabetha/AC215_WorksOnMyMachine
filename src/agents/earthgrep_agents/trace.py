"""Permanent agent traces: one gzipped JSONL file per job.

    gs://earthgrep-dev-layers/traces/YYYY/MM/DD/<job_id>.jsonl.gz      (App VMs: create-only, IAM condition traces/)
    data/traces/YYYY/MM/DD/<job_id>.jsonl.gz                           (laptop and tests: EARTHGREP_STORE unset)

Line 1 is the header (prompt version hash, model ids, budgets, code version, the query); then one line per step in
order: `llm` (the messages added since the previous call, request settings, the response content exactly as the API
returned it, thinking blocks included, usage, latency), `vision` (one image check), `tool` (name, arguments, result
cut to ~20 KB); the last line is the footer (status, cost, tokens, budget). Images never go into the file, only their
chip_id. Secrets never go in either: nothing secret enters the model's context, and as a second guard every line is
scrubbed of the values of the secret environment variables and anything shaped like an Anthropic key. The user's
query text is kept (test users only, MS2)."""

import gzip
import hashlib
import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from earthgrep.runlog import get_logger
from earthgrep_agents import prompts

log = get_logger("agents")
MAX_FIELD_BYTES = 20_000
SECRET_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_API_KEY_FALLBACK",
    "SEARCH_INTERNAL_TOKEN",
    "POSTGRES_PASSWORD",
    "REDIS_PASSWORD",
    "EARTHGREP_SESSION_SECRET",
    "CLOUDFLARE_TUNNEL_TOKEN",
)
_KEY_SHAPE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")
_METADATA_TOKEN = "http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/token"


def prompt_version() -> str:
    """Hash of everything the models are told: system prompts and tool definitions."""
    blob = json.dumps(
        {"system": prompts.SYSTEM, "tools": prompts.tools(1), "vision": prompts.VISION_SYSTEM}, sort_keys=True
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def _plain(x: Any) -> Any:
    if hasattr(x, "model_dump"):
        return x.model_dump(mode="json", exclude_none=True)
    return x


def clean(x: Any) -> Any:
    """JSON-safe copy: SDK objects -> dicts, images -> a marker, strings and bytes cut to MAX_FIELD_BYTES."""
    x = _plain(x)
    if isinstance(x, dict):
        if x.get("type") == "image":
            return {"type": "image", "omitted": "image data not traced (see chip_id in the tool events)"}
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [clean(v) for v in x]
    if isinstance(x, bytes):
        return f"<{len(x)} bytes>"
    if isinstance(x, str) and len(x) > MAX_FIELD_BYTES:
        return x[:MAX_FIELD_BYTES] + f"... [cut, {len(x)} chars in total]"
    return x


class Trace:
    def __init__(self, job_id: str, header: dict[str, Any]) -> None:
        self.job_id = job_id
        self.t0 = time.monotonic()
        self.created = datetime.now(UTC)
        self.lines: list[dict[str, Any]] = [{"type": "header", "job_id": job_id, "ts": self._ts(), **header}]
        self.steps = 0

    @staticmethod
    def _ts() -> str:
        return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def add(self, kind: str, **data: Any) -> None:
        if kind != "footer":
            self.steps += 1
        line = {"type": kind, "n": self.steps, "ts": self._ts(), "t_ms": int((time.monotonic() - self.t0) * 1000)}
        self.lines.append(line | clean(data))

    def dumps(self) -> bytes:
        secrets = [v for k in SECRET_ENV if len(v := os.environ.get(k, "")) >= 8]
        out = []
        for line in self.lines:
            s = json.dumps(line, separators=(",", ":"), default=str)
            for v in secrets:
                s = s.replace(v, "<redacted>")
            out.append(_KEY_SHAPE.sub("<redacted>", s))
        return gzip.compress(("\n".join(out) + "\n").encode())

    def object_name(self) -> str:
        return f"traces/{self.created:%Y/%m/%d}/{self.job_id}.jsonl.gz"

    async def save(self, store: str | None, local_dir: Path) -> str:
        """Write the file; returns its URI. gs:// stores upload with the VM's service account (metadata server)."""
        data = self.dumps()
        name = self.object_name()
        if store and store.startswith("gs://"):
            bucket = store.removeprefix("gs://").split("/")[0]
            async with httpx.AsyncClient(timeout=30) as c:
                tok = await c.get(_METADATA_TOKEN, headers={"Metadata-Flavor": "Google"})
                tok.raise_for_status()
                r = await c.post(
                    f"https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o",
                    params={"uploadType": "media", "name": name, "ifGenerationMatch": "0"},
                    headers={
                        "Authorization": f"Bearer {tok.json()['access_token']}",
                        "Content-Type": "application/gzip",
                    },
                    content=data,
                )
                r.raise_for_status()
            return f"gs://{bucket}/{name}"
        path = local_dir / name.removeprefix("traces/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path)
