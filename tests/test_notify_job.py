"""The notify job: alert for an existing decision, live mode only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from effortlens.config import AlwaysNotify, AppConfig, Escalation
from effortlens.core.errors import ConfigurationError
from effortlens.core.models import (
    Alert,
    BusinessImpact,
    Category,
    LLMLabels,
    Mode,
    ScoreResult,
    Signals,
    TicketHistory,
)
from effortlens.db.models import Correction, Decision, Notification
from effortlens.db.session import SessionFactory, session_scope
from effortlens.worker.notify_job import run_notify_job
from effortlens.worker.pipeline import Deps
from effortlens.worker.queue import ClaimedJob

pytestmark = pytest.mark.db

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)


class Source:
    def fetch_history(self, ticket_id: str) -> TicketHistory:
        return TicketHistory(
            ticket_id=ticket_id,
            subject="Reader broken, mail me at ana@example.com",
            created_at=NOW,
            url="https://z.example/t/1",
        )


class Notifier:
    def __init__(self) -> None:
        self.alerts: list[Alert] = []
        self.errors: list[Exception] = []

    def notify(self, alert: Alert) -> str | None:
        if self.errors:
            raise self.errors.pop(0)
        self.alerts.append(alert)
        return f"ref-{len(self.alerts)}"


@pytest.fixture
def notifier() -> Notifier:
    return Notifier()


def make_deps(notifier: Notifier, **config: Any) -> Deps:
    cfg = AppConfig(**{"mode": Mode.LIVE, **config})
    return Deps(source=Source(), llm=None, notifier=notifier, config=cfg)  # type: ignore[arg-type]


def add_decision(
    session_factory: SessionFactory, *, ces: float = 3.0, uncertain: bool = True
) -> int:
    result = ScoreResult(
        ticket_id="1001",
        ces=ces,
        breakdown={"base": 1.0},
        signals=Signals(),
        labels=LLMLabels(
            category=Category.HARDWARE,
            business_impact=BusinessImpact.DEGRADED,
            frustration=1,
            customer_repeating_info=False,
            confidence=0.3,
            reason="Unsure.",
        ),
        uncertain=uncertain,
        model="m",
        prompt_version="v1",
    )
    with session_scope(session_factory) as session:
        decision = Decision(
            ticket_id="1001",
            mode="live",
            ces=ces,
            uncertain=uncertain,
            result=result.model_dump(mode="json"),
        )
        session.add(decision)
        session.flush()
        return decision.id


def job(decision_id: int) -> ClaimedJob:
    return ClaimedJob(
        id=1,
        kind="notify",
        ticket_id="1001",
        payload={"decision_id": decision_id, "requested_by": "U1"},
        attempt=1,
    )


def correct(session_factory: SessionFactory, decision_id: int, score: float) -> None:
    with session_scope(session_factory) as session:
        session.add(
            Correction(
                decision_id=decision_id,
                ticket_id="1001",
                old_score=3.0,
                new_score=score,
                corrected_by="U1",
                origin="web",
            )
        )


def test_sends_with_the_corrected_score_even_though_uncertain(
    session_factory: SessionFactory, notifier: Notifier
) -> None:
    did = add_decision(session_factory)
    correct(session_factory, did, 5.5)
    msg = run_notify_job(session_factory, make_deps(notifier), job(did), NOW)
    assert msg == "sent to 1 channel(s)"
    (alert,) = notifier.alerts
    assert alert.channel == "#support-leads"
    assert alert.result.ces == 5.5 and alert.result.uncertain is False
    assert "ana@example.com" not in alert.subject
    with session_scope(session_factory) as session:
        row = session.scalars(select(Notification)).one()
        assert (row.decision_id, row.score, row.reason, row.message_ref) == (
            did,
            5.5,
            "threshold",
            "ref-1",
        )


@pytest.mark.parametrize("mode", [Mode.DRY_RUN, Mode.SHADOW])
def test_skipped_outside_live_mode(
    session_factory: SessionFactory, notifier: Notifier, mode: Mode
) -> None:
    did = add_decision(session_factory)
    correct(session_factory, did, 6.0)
    msg = run_notify_job(session_factory, make_deps(notifier, mode=mode), job(did), NOW)
    assert msg is not None and msg.startswith("skipped")
    assert notifier.alerts == []


def test_cooldown_applies(session_factory: SessionFactory, notifier: Notifier) -> None:
    did = add_decision(session_factory)
    correct(session_factory, did, 5.5)
    with session_scope(session_factory) as session:
        session.add(
            Notification(
                decision_id=did,
                ticket_id="1001",
                channel="#support-leads",
                score=5.4,
                reason="threshold",
                created_at=NOW - timedelta(hours=1),
            )
        )
    msg = run_notify_job(session_factory, make_deps(notifier), job(did), NOW)
    assert msg == "skipped: cooldown"
    assert notifier.alerts == []


def test_routes_by_category_and_always_notify(
    session_factory: SessionFactory, notifier: Notifier
) -> None:
    did = add_decision(session_factory)
    correct(session_factory, did, 5.5)
    esc = Escalation(
        routes={"hardware": "#hw"},
        always_notify=[AlwaysNotify(business_impact="degraded", channel="#vip")],
    )
    run_notify_job(session_factory, make_deps(notifier, escalation=esc), job(did), NOW)
    assert [a.channel for a in notifier.alerts] == ["#vip", "#hw"]


def test_below_threshold_is_skipped(session_factory: SessionFactory, notifier: Notifier) -> None:
    did = add_decision(session_factory)
    correct(session_factory, did, 2.0)
    assert run_notify_job(session_factory, make_deps(notifier), job(did), NOW) == (
        "skipped: below_threshold"
    )


def test_all_channels_failing_fails_the_job(
    session_factory: SessionFactory, notifier: Notifier
) -> None:
    did = add_decision(session_factory)
    correct(session_factory, did, 5.5)
    notifier.errors.append(ConfigurationError("not_in_channel"))
    with pytest.raises(ConfigurationError):
        run_notify_job(session_factory, make_deps(notifier), job(did), NOW)
    with session_scope(session_factory) as session:
        assert session.scalars(select(Notification)).first() is None


def test_bad_payload_and_missing_decision(
    session_factory: SessionFactory, notifier: Notifier
) -> None:
    deps = make_deps(notifier)
    with pytest.raises(ConfigurationError):
        run_notify_job(session_factory, deps, ClaimedJob(1, "notify", "1", None, 1), NOW)
    with pytest.raises(ConfigurationError):
        run_notify_job(session_factory, deps, job(999), NOW)
