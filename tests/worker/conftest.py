"""In-memory fakes for the three ports, plus helpers for worker tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from effortlens.config import AppConfig
from effortlens.core.errors import TicketNotFound
from effortlens.core.models import (
    Alert,
    BusinessImpact,
    Category,
    LabelResult,
    LLMLabels,
    ScoreResult,
    TicketHistory,
)
from effortlens.db.models import Job
from effortlens.worker.pipeline import Deps
from effortlens.worker.queue import enqueue


class FakeSource:
    def __init__(self) -> None:
        self.tickets: dict[str, TicketHistory] = {}
        self.writes: list[tuple[TicketHistory, ScoreResult]] = []
        self.errors: list[Exception] = []

    def add(self, history: TicketHistory) -> None:
        self.tickets[history.ticket_id] = history

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        if self.errors:
            raise self.errors.pop(0)
        try:
            return self.tickets[ticket_id]
        except KeyError:
            raise TicketNotFound(ticket_id) from None

    def write_score(self, history: TicketHistory, result: ScoreResult) -> None:
        self.writes.append((history, result))

    def write_correction(
        self, ticket_id: str, *, old_score: float, new_score: float, corrected_by: str
    ) -> None:
        raise NotImplementedError


class FakeLLM:
    def __init__(self) -> None:
        self.labels = LLMLabels(
            category=Category.HARDWARE,
            business_impact=BusinessImpact.DEGRADED,
            frustration=0,
            customer_repeating_info=False,
            confidence=0.9,
            reason="The reader fails to pair.",
        )
        self.seen: list[TicketHistory] = []
        # Raised one per call, in order, before any labels are returned.
        self.errors: list[Exception] = []

    def label(self, history: TicketHistory) -> LabelResult:
        self.seen.append(history)
        if self.errors:
            raise self.errors.pop(0)
        return LabelResult(
            labels=self.labels,
            model="fake-model",
            prompt_version="v1",
            latency_ms=12,
            input_tokens=100,
            output_tokens=20,
            cost_usd=0.001,
        )


class FakeNotifier:
    def __init__(self) -> None:
        self.alerts: list[Alert] = []
        self.errors: list[Exception] = []

    def notify(self, alert: Alert) -> str | None:
        if self.errors:
            raise self.errors.pop(0)
        self.alerts.append(alert)
        return f"msg-{len(self.alerts)}"


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()


@pytest.fixture
def make_deps(source: FakeSource, llm: FakeLLM, notifier: FakeNotifier) -> Callable[..., Deps]:
    def _make(config: AppConfig | None = None, **overrides: Any) -> Deps:
        cfg = config or AppConfig()
        if overrides:
            cfg = cfg.model_copy(update=overrides)
        return Deps(source=source, llm=llm, notifier=notifier, config=cfg)

    return _make


@pytest.fixture
def add_job() -> Callable[..., int]:
    """Enqueue a job with an explicit run_after (enqueue uses the database clock)."""

    def _add(session: Session, ticket_id: str, event_id: str, run_after: datetime) -> int:
        assert enqueue(session, ticket_id, event_id)
        job_id = session.execute(
            update(Job)
            .where(Job.ticket_id == ticket_id, Job.event_id == event_id)
            .values(run_after=run_after)
            .returning(Job.id)
        ).scalar_one()
        session.commit()
        return job_id

    return _add
