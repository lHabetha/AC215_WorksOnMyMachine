"""Structured logging with a run_id (docs/CONTEXT.md 9 and 16.5: every query is reproducible from its log).

Usage:
    log = get_logger("search")
    with run("search") as run_id:
        log.info("scored layer", extra={"level_m": 80, "cells": 1_340_000})
Each record is one JSON line on stderr: {"ts", "level", "component", "run_id", "msg", ...extra}.
"""

import contextlib
import contextvars
import json
import logging
import sys
import uuid
from collections.abc import Generator
from datetime import UTC, datetime
from typing import Any, TextIO

_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("run_id", default=None)
_RECORD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
_STD_ATTRS = _RECORD_ATTRS | {"component"}


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"


def current_run_id() -> str | None:
    return _run_id.get()


@contextlib.contextmanager
def run(run_id: str | None = None) -> Generator[str]:
    token = _run_id.set(run_id or new_run_id())
    try:
        yield _run_id.get() or ""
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
        # Extras never overwrite the fixed keys (e.g. extra={'level': 80} becomes 'x_level').
        out.update({(f"x_{k}" if k in out else k): v for k, v in vars(record).items() if k not in _STD_ATTRS})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


class _StderrHandler(logging.StreamHandler):
    """Writes to whatever sys.stderr is at emit time (not at creation), so redirected or captured stderr works."""

    @property
    def stream(self) -> TextIO:
        return sys.stderr

    @stream.setter
    def stream(self, _: TextIO) -> None:
        pass


class _ComponentAdapter(logging.LoggerAdapter):
    """Adds the component, merges per-call extra, and renames extra keys that LogRecord reserves (e.g. 'name'),
    which logging would otherwise reject with a KeyError."""

    def process(self, msg: object, kwargs: Any) -> tuple[object, Any]:
        msg, kwargs = super().process(msg, kwargs)
        kwargs["extra"] = {(f"x_{k}" if k in _RECORD_ATTRS else k): v for k, v in kwargs["extra"].items()}
        return msg, kwargs


def get_logger(component: str, level: int = logging.INFO) -> logging.LoggerAdapter:
    log = logging.getLogger(f"earthgrep.{component}")
    if not log.handlers:
        h = _StderrHandler()
        h.setFormatter(JsonFormatter())
        log.addHandler(h)
        log.setLevel(level)
        log.propagate = False
    return _ComponentAdapter(log, {"component": component}, merge_extra=True)
