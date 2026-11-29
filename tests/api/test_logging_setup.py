from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterator
from datetime import datetime

import pytest

from effortlens.logging_setup import JsonFormatter, configure_logging


def _record(msg: str = "hello %s", args: tuple[object, ...] = ("world",)) -> logging.LogRecord:
    return logging.LogRecord("effortlens.test", logging.WARNING, __file__, 1, msg, args, None)


def test_formatter_writes_one_json_object() -> None:
    rec = _record()
    rec.ticket_id = "1001"
    rec.status = "queued"
    line = JsonFormatter().format(rec)
    assert "\n" not in line
    data = json.loads(line)
    assert data["level"] == "WARNING"
    assert data["logger"] == "effortlens.test"
    assert data["message"] == "hello world"
    assert data["ticket_id"] == "1001"
    assert data["status"] == "queued"
    assert datetime.fromisoformat(data["timestamp"]).tzinfo is not None
    # Standard LogRecord attributes are not repeated as fields.
    assert "args" not in data
    assert "pathname" not in data


def test_formatter_handles_exceptions_and_odd_values() -> None:
    try:
        raise ValueError("boom\nsecond line")
    except ValueError:
        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    rec.when = datetime(2026, 1, 1)
    line = JsonFormatter().format(rec)
    assert "\n" not in line
    data = json.loads(line)
    assert "ValueError: boom" in data["exc_info"]
    assert data["when"] == "2026-01-01 00:00:00"


@pytest.fixture
def restore_root_logger() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restore_root_logger")
def test_configure_logging_writes_json_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("debug")
    configure_logging("debug")  # idempotent: still one handler
    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert root.level == logging.DEBUG
    logging.getLogger("effortlens.demo").info("ready", extra={"event_id": "e1"})
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["message"] == "ready"
    assert data["event_id"] == "e1"
