import json
import logging

from earthgrep.runlog import JsonFormatter, get_logger, run


def test_log_lines_carry_run_id_and_extra(capsys):
    log = get_logger("test")
    with run("r-1"):
        log.info("hello", extra={"cells": 3})
    rec = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert rec["run_id"] == "r-1"
    assert rec["component"] == "test"
    assert rec["cells"] == 3


def test_extras_cannot_overwrite_fixed_keys(capsys):
    log = get_logger("test")
    log.info("x", extra={"level": 80, "msg_count": 1})
    rec = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert rec["level"] == "INFO"
    assert rec["x_level"] == 80


def test_reserved_record_keys_are_renamed(capsys):
    get_logger("test").info("x", extra={"name": "uspvdb", "args": 1})
    rec = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert rec["x_name"] == "uspvdb"
    assert rec["x_args"] == 1


def test_formatter_without_run():
    rec = logging.makeLogRecord({"msg": "x", "levelname": "INFO", "name": "n"})
    assert json.loads(JsonFormatter().format(rec))["run_id"] is None
