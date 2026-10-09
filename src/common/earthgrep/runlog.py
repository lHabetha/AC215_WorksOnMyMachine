"""Structured logging with a run_id (docs/CONTEXT.md 9 and 16.5: every query is reproducible from its log).

Usage:
    log = get_logger("search")
    with run("search") as run_id:
        log.info("scored layer", extra={"level_m": 80, "cells": 1_340_000})
Each record is one JSON line on stderr: {"ts", "level", "component", "run_id", "msg", ...extra}.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import sys
import uuid
from datetime import UTC, datetime

_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("run_id", default=None)
_STD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "component"}


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"


def current_run_id() -> str | None:
    return _run_id.get()


@contextlib.contextmanager
def run(run_id: str | None = None):
    token = _run_id.set(run_id or new_run_id())
    try:
        yield _run_id.get()
    finally:
        _run_id.reset(token)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "component": getattr(record, "component", record.name),
            "run_id": _run_id.get(),
            "msg": record.getMessage(),
        }
        out.update({k: v for k, v in vars(record).items() if k not in _STD_ATTRS})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


class _ComponentAdapter(logging.LoggerAdapter):
    """Adds component and keeps per-call extra (LoggerAdapter's merge_extra needs Python 3.13)."""

    def process(self, msg, kwargs):
        kwargs["extra"] = {**self.extra, **kwargs.get("extra", {})}
        return msg, kwargs


def get_logger(component: str, level: int = logging.INFO) -> logging.LoggerAdapter:
    log = logging.getLogger(f"earthgrep.{component}")
    if not log.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(JsonFormatter())
        log.addHandler(h)
        log.setLevel(level)
        log.propagate = False
    return _ComponentAdapter(log, {"component": component})
