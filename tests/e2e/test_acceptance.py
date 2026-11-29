"""Acceptance scenarios, run in-process through the real wiring and worker.

Tickets come from the demo file, labels from the offline FakeLLM, alerts go to
a recording notifier. Nothing leaves the machine. All but the backtest need
Postgres and are skipped without it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from effortlens.adapters.notifiers.corrections import apply_correction
from effortlens.cli import app
from effortlens.config import (
    AppConfig,
    Escalation,
    LLMConfig,
    NotifierConfig,
    Secrets,
    SourceConfig,
)
from effortlens.core.errors import LLMUnavailable
from effortlens.core.models import Alert, LabelResult, Mode, ScoreResult, TicketHistory
from effortlens.core.ports import LLMClient, TicketSource
from effortlens.db.models import Correction, Decision, DecisionStatus, Job, JobStatus, Notification
from effortlens.db.session import SessionFactory, session_scope
from effortlens.wiring import build_deps
from effortlens.worker.pipeline import Deps
from effortlens.worker.queue import enqueue
from effortlens.worker.runner import run_once

REPO = Path(__file__).resolve().parents[2]
DEMO_TICKETS = REPO / "data" / "demo" / "tickets.jsonl"
DEMO_LABELS = REPO / "data" / "demo" / "labels.jsonl"
HARDWARE_CHANNEL = "#support-hardware"


class RecordingSource:
    """Wraps the wired source and records every write that reaches it."""

    def __init__(self, inner: TicketSource) -> None:
        self.inner = inner
        self.scores: list[ScoreResult] = []
        self.corrections: list[dict[str, Any]] = []

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        return self.inner.fetch_history(ticket_id)

    def write_score(self, history: TicketHistory, result: ScoreResult) -> None:
        self.scores.append(result)
        self.inner.write_score(history, result)

    def write_correction(
        self, ticket_id: str, *, old_score: float, new_score: float, corrected_by: str
    ) -> None:
        self.corrections.append(
            {
                "ticket_id": ticket_id,
                "old_score": old_score,
                "new_score": new_score,
                "corrected_by": corrected_by,
            }
        )
        self.inner.write_correction(
            ticket_id, old_score=old_score, new_score=new_score, corrected_by=corrected_by
        )


class RecordingNotifier:
    def __init__(self) -> None:
        self.alerts: list[Alert] = []

    def notify(self, alert: Alert) -> str | None:
        self.alerts.append(alert)
        return f"msg-{len(self.alerts)}"


class SwitchableLLM:
    """The wired LLM behind an on/off switch that simulates a provider outage."""

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.down = False
        self.calls = 0

    def label(self, history: TicketHistory) -> LabelResult:
        self.calls += 1
        if self.down:
            raise LLMUnavailable("provider unreachable")
        return self.inner.label(history)


def _config() -> AppConfig:
    return AppConfig(
        mode=Mode.LIVE,
        llm=LLMConfig(provider="fake"),
        source=SourceConfig(type="file", path=str(DEMO_TICKETS)),
        notifier=NotifierConfig(type="console"),
        escalation=Escalation(routes={"hardware": HARDWARE_CHANNEL}),
    )


def _deps(llm: LLMClient | None = None) -> tuple[Deps, RecordingSource, RecordingNotifier]:
    # No .env: nothing in this wiring needs a secret.
    wired = build_deps(_config(), Secrets(_env_file=None))  # type: ignore[call-arg]
    source = RecordingSource(wired.source)
    notifier = RecordingNotifier()
    deps = replace(wired, source=source, notifier=notifier, llm=llm or wired.llm)
    return deps, source, notifier


def _enqueue(session_factory: SessionFactory, ticket_id: str, event_id: str) -> None:
    with session_scope(session_factory) as session:
        assert enqueue(session, ticket_id, event_id)


def _drain(session_factory: SessionFactory, deps: Deps) -> None:
    while run_once(session_factory, deps):
        pass


def _latest_decision(session_factory: SessionFactory, ticket_id: str) -> Decision:
    with session_factory() as s:
        decision = s.scalars(
            select(Decision).where(Decision.ticket_id == ticket_id).order_by(Decision.id.desc())
        ).first()
        assert decision is not None
        return decision


def _job(session_factory: SessionFactory, ticket_id: str) -> Job:
    with session_factory() as s:
        job = s.scalars(select(Job).where(Job.ticket_id == ticket_id)).one()
        return job


@pytest.mark.db
def test_first_contact_scores_low_without_alert(session_factory: SessionFactory) -> None:
    deps, source, notifier = _deps()
    _enqueue(session_factory, "demo-first-contact", "evt-1")

    _drain(session_factory, deps)

    decision = _latest_decision(session_factory, "demo-first-contact")
    assert decision.status == DecisionStatus.SCORED
    assert decision.ces is not None
    assert decision.ces < deps.config.escalation.threshold
    # FakeLLM labels this "other" at low confidence, so it is also uncertain.
    assert decision.escalation_reason in ("below_threshold", "uncertain")
    assert notifier.alerts == []
    with session_factory() as s:
        assert list(s.scalars(select(Notification))) == []
    assert _job(session_factory, "demo-first-contact").status == JobStatus.DONE


@pytest.mark.db
def test_third_message_after_two_transfers_escalates_to_hardware(
    session_factory: SessionFactory,
) -> None:
    deps, source, notifier = _deps()
    history = source.fetch_history("demo-escalation")
    assert sum(c.author_role == "customer" for c in history.comments) == 3
    assert len(history.transfers) == 2
    _enqueue(session_factory, "demo-escalation", "evt-1")

    _drain(session_factory, deps)

    decision = _latest_decision(session_factory, "demo-escalation")
    assert decision.ces is not None
    assert decision.ces >= deps.config.escalation.threshold
    assert decision.category == "hardware"
    assert decision.written_to_source is True
    assert decision.escalation_reason == "threshold"

    assert [r.ces for r in source.scores] == [decision.ces]
    assert source.scores[0].ticket_id == "demo-escalation"

    assert len(notifier.alerts) == 1
    alert = notifier.alerts[0]
    assert alert.channel == HARDWARE_CHANNEL
    assert alert.decision_id == decision.id
    assert alert.result.ces == decision.ces


@pytest.mark.db
def test_lead_correction_is_stored_and_written_back(session_factory: SessionFactory) -> None:
    deps, source, notifier = _deps()
    _enqueue(session_factory, "demo-escalation", "evt-1")
    _drain(session_factory, deps)
    decision = _latest_decision(session_factory, "demo-escalation")
    assert decision.ces is not None
    assert len(notifier.alerts) == 1

    with session_scope(session_factory) as session:
        apply_correction(
            session,
            deps.source,
            decision_id=notifier.alerts[0].decision_id,
            new_score=3.0,
            corrected_by="lead (U123)",
        )

    with session_factory() as s:
        rows = list(s.scalars(select(Correction)))
    assert len(rows) == 1
    row = rows[0]
    assert row.decision_id == decision.id
    assert row.ticket_id == "demo-escalation"
    assert row.old_score == decision.ces
    assert row.new_score == 3.0
    assert row.corrected_by == "lead (U123)"
    assert row.origin == "slack"

    assert source.corrections == [
        {
            "ticket_id": "demo-escalation",
            "old_score": decision.ces,
            "new_score": 3.0,
            "corrected_by": "lead (U123)",
        }
    ]
    # And it reached the wired FileSource, not just the wrapper.
    inner_writes = source.inner.writes  # type: ignore[attr-defined]
    assert inner_writes[-1]["type"] == "correction"
    assert inner_writes[-1]["new_score"] == 3.0


@pytest.mark.db
def test_llm_outage_keeps_job_pending_until_backoff_then_scores(
    session_factory: SessionFactory,
) -> None:
    wired_llm = build_deps(_config(), Secrets(_env_file=None)).llm  # type: ignore[call-arg]
    llm = SwitchableLLM(wired_llm)
    deps, source, notifier = _deps(llm)
    _enqueue(session_factory, "demo-escalation", "evt-1")
    # A little ahead of the database clock that set run_after on enqueue.
    now = datetime.now(UTC) + timedelta(seconds=1)

    llm.down = True
    assert run_once(session_factory, deps, now=now) is True

    job = _job(session_factory, "demo-escalation")
    assert job.status == JobStatus.PENDING
    assert job.attempts == 1
    assert job.last_error == "LLMUnavailable"
    assert job.run_after > now
    with session_factory() as s:
        assert list(s.scalars(select(Decision))) == []
    assert source.scores == []
    assert notifier.alerts == []

    # Back up, but the backoff has not passed: nothing is due.
    llm.down = False
    assert run_once(session_factory, deps, now=now + timedelta(seconds=5)) is False
    assert llm.calls == 1

    assert run_once(session_factory, deps, now=job.run_after + timedelta(seconds=1)) is True

    job = _job(session_factory, "demo-escalation")
    assert job.status == JobStatus.DONE
    assert job.attempts == 2
    decision = _latest_decision(session_factory, "demo-escalation")
    assert decision.status == DecisionStatus.SCORED
    assert decision.job_id == job.id
    assert decision.ces is not None
    assert llm.calls == 2


def test_backtest_reports_recall_precision_consistency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Away from the repo, so the CLI finds neither a local .env nor config.yaml.
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.yaml"
    config.write_text("mode: dry-run\n", encoding="utf-8")
    md = tmp_path / "report.md"
    js = tmp_path / "report.json"

    result = CliRunner().invoke(
        app,
        [
            "backtest",
            "--config",
            str(config),
            "--llm",
            "fake",
            "--runs",
            "2",
            "--limit",
            "200",
            "--tickets",
            str(DEMO_TICKETS),
            "--labels",
            str(DEMO_LABELS),
            "--out",
            str(md),
            "--json",
            str(js),
        ],
    )

    assert result.exit_code == 0, result.output
    report = json.loads(js.read_text(encoding="utf-8"))
    assert report["tickets"] == 200
    assert report["runs"] == 2
    assert report["model"] == "fake"
    assert report["high"]["recall"] is not None
    assert report["high"]["precision"] is not None
    assert report["consistency"]["tickets"] == 200
    assert report["consistency"]["mean_range"] is not None

    markdown = md.read_text(encoding="utf-8")
    for metric in ("Recall (high)", "Precision (high)", "Consistency (mean CES range)"):
        assert metric in markdown
