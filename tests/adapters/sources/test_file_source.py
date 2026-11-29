from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from effortlens.adapters.sources.file import FileSource
from effortlens.core.errors import TicketNotFound
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LLMLabels,
    ScoreResult,
    Signals,
    TicketHistory,
)


def _result(ticket_id: str) -> ScoreResult:
    return ScoreResult(
        ticket_id=ticket_id,
        ces=5.5,
        breakdown={"base": 1.0, "customer_messages": 1.5, "impact": 3.0},
        signals=Signals(),
        labels=LLMLabels(
            category=Category.BILLING,
            business_impact=BusinessImpact.BLOCKED,
            frustration=1,
            customer_repeating_info=False,
            confidence=0.9,
            reason="Charged twice.",
        ),
        uncertain=False,
        model="fake",
        prompt_version="v1",
    )


@pytest.fixture
def tickets_file(tmp_path: Path, make_history: Callable[..., TicketHistory]) -> Path:
    a = make_history([("customer", "Hi"), ("agent", "Hello")], ticket_id="1")
    b = make_history(ticket_id="2", subject="Second")
    path = tmp_path / "tickets.jsonl"
    path.write_text(a.model_dump_json() + "\n\n" + b.model_dump_json() + "\n", encoding="utf-8")
    return path


def test_round_trip(tickets_file: Path, make_history: Callable[..., TicketHistory]) -> None:
    src = FileSource(tickets_file)
    assert src.ticket_ids() == ["1", "2"]
    assert [h.subject for h in src.all()] == ["Card reader keeps disconnecting", "Second"]
    expected = make_history([("customer", "Hi"), ("agent", "Hello")], ticket_id="1")
    assert src.fetch_history("1") == expected


def test_missing_ticket(tickets_file: Path) -> None:
    with pytest.raises(TicketNotFound):
        FileSource(tickets_file).fetch_history("999")


def test_invalid_line_names_the_line(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"ticket_id": "1"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="bad.jsonl:1"):
        FileSource(path)


def test_writes_in_memory_only(tickets_file: Path) -> None:
    src = FileSource(tickets_file)
    src.write_score(src.fetch_history("1"), _result("1"))
    assert src.writes[0]["type"] == "score"
    assert src.writes[0]["ticket_id"] == "1"
    assert src.writes[0]["ces"] == 5.5
    assert src.writes[0]["category"] == "billing"


def test_writes_appended_to_out_path(tickets_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "writes.jsonl"
    original = tickets_file.read_text(encoding="utf-8")
    src = FileSource(tickets_file, out_path=out)

    src.write_score(src.fetch_history("2"), _result("2"))
    src.write_correction("2", old_score=5.5, new_score=3.0, corrected_by="lead@example.com")

    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert lines == src.writes
    assert lines[1] == {
        "type": "correction",
        "ticket_id": "2",
        "old_score": 5.5,
        "new_score": 3.0,
        "corrected_by": "lead@example.com",
    }
    assert lines[0]["breakdown"] == {"base": 1.0, "customer_messages": 1.5, "impact": 3.0}
    assert tickets_file.read_text(encoding="utf-8") == original


def test_build_source_passes_out_path(tickets_file: Path, tmp_path: Path) -> None:
    from effortlens.config import AppConfig, Secrets
    from effortlens.wiring import build_source

    out = tmp_path / "writes.jsonl"
    config = AppConfig.model_validate(
        {"source": {"type": "file", "path": str(tickets_file), "out_path": str(out)}}
    )
    src = build_source(config, Secrets(_env_file=None))
    assert isinstance(src, FileSource)
    src.write_correction("2", old_score=5.5, new_score=3.0, corrected_by="UL")
    assert json.loads(out.read_text(encoding="utf-8"))["new_score"] == 3.0
