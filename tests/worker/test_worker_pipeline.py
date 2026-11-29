from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from effortlens.config import AppConfig, Escalation, Weights
from effortlens.core.errors import ConfigurationError, LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import Mode
from effortlens.core.pii import mask_history
from effortlens.db.models import Decision, DecisionStatus, Notification
from effortlens.worker.pipeline import process_ticket

pytestmark = pytest.mark.db

# Same T0 as make_history in tests/conftest.py.
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=3)
# Low enough that the default fake labels (impact "degraded") escalate.
LOW_THRESHOLD = Escalation(threshold=1.5)


def _config(mode: Mode, **fields: Any) -> AppConfig:
    return AppConfig(mode=mode, escalation=LOW_THRESHOLD, **fields)


def _notifications(session: Any) -> list[Notification]:
    return list(session.scalars(select(Notification).order_by(Notification.id)))


def test_dry_run_stores_decision_only(
    session: Any, make_deps: Any, make_history: Any, source: Any, notifier: Any
) -> None:
    source.add(make_history())
    deps = make_deps(_config(Mode.DRY_RUN))

    decision = process_ticket(session, deps, "1001", job_id=None, now=NOW)
    session.commit()

    assert decision.id is not None
    assert decision.status == DecisionStatus.SCORED
    assert decision.mode == "dry-run"
    assert decision.ces is not None and 1.0 <= decision.ces <= 7.0
    assert decision.category == "hardware"
    assert decision.business_impact == "degraded"
    assert decision.confidence == 0.9
    assert decision.reason == "The reader fails to pair."
    assert decision.result is not None and decision.result["ticket_id"] == "1001"
    assert decision.model == "fake-model"
    assert decision.prompt_version == "v1"
    assert decision.latency_ms == 12
    assert decision.cost_usd == 0.001
    assert decision.written_to_source is False
    # Shows what would have happened, but nothing left the database.
    assert decision.escalation_reason == "threshold"
    assert source.writes == []
    assert notifier.alerts == []
    assert _notifications(session) == []


def test_shadow_writes_back_but_never_notifies(
    session: Any, make_deps: Any, make_history: Any, source: Any, notifier: Any
) -> None:
    history = make_history()
    source.add(history)

    decision = process_ticket(session, make_deps(_config(Mode.SHADOW)), "1001", now=NOW)
    session.commit()

    assert decision.written_to_source is True
    assert len(source.writes) == 1
    written_history, written_result = source.writes[0]
    assert written_history is history
    assert written_result.ces == decision.ces
    assert decision.escalation_reason == "threshold"
    assert notifier.alerts == []
    assert _notifications(session) == []


def test_live_writes_back_and_notifies_each_channel(
    session: Any, make_deps: Any, make_history: Any, source: Any, notifier: Any
) -> None:
    history = make_history(url="https://example.test/tickets/1001")
    source.add(history)

    decision = process_ticket(session, make_deps(_config(Mode.LIVE)), "1001", job_id=None, now=NOW)
    session.commit()

    assert decision.written_to_source is True
    assert len(source.writes) == 1
    assert decision.escalation_reason == "threshold"
    assert [a.channel for a in notifier.alerts] == ["#support-leads"]
    alert = notifier.alerts[0]
    assert alert.decision_id == decision.id
    assert alert.ticket_url == "https://example.test/tickets/1001"
    assert alert.result.ces == decision.ces

    rows = _notifications(session)
    assert len(rows) == 1
    assert rows[0].decision_id == decision.id
    assert rows[0].channel == "#support-leads"
    assert rows[0].message_ref == "msg-1"
    assert rows[0].score == decision.ces
    assert rows[0].created_at == NOW


def test_channel_config_error_keeps_the_decision(
    session: Any, make_deps: Any, make_history: Any, source: Any, notifier: Any
) -> None:
    source.add(make_history())
    notifier.errors = [ConfigurationError("slack: not_in_channel for #support-leads")]

    decision = process_ticket(session, make_deps(_config(Mode.LIVE)), "1001", job_id=None, now=NOW)
    session.commit()

    assert decision.status == DecisionStatus.SCORED
    assert decision.written_to_source is True
    assert decision.error == (
        "alert not sent: #support-leads: slack: not_in_channel for #support-leads"
    )
    # Nothing was posted, so the cooldown must not start.
    assert _notifications(session) == []


def test_llm_sees_masked_history_source_gets_original(
    session: Any, make_deps: Any, make_history: Any, source: Any, llm: Any
) -> None:
    history = make_history([("customer", "Call me on +1 415 555 0100 or jane@example.com")])
    source.add(history)

    process_ticket(session, make_deps(_config(Mode.SHADOW, mask_pii=True)), "1001", now=NOW)

    assert llm.seen == [mask_history(history)]
    assert source.writes[0][0] is history


def test_mask_pii_off_sends_original(
    session: Any, make_deps: Any, make_history: Any, source: Any, llm: Any
) -> None:
    history = make_history()
    source.add(history)

    process_ticket(session, make_deps(_config(Mode.DRY_RUN, mask_pii=False)), "1001", now=NOW)

    assert llm.seen[0] is history


def test_invalid_llm_output_stores_unscored(
    session: Any, make_deps: Any, make_history: Any, source: Any, llm: Any, notifier: Any
) -> None:
    source.add(make_history())
    llm.errors = [LLMInvalidOutput("model returned no JSON")]

    decision = process_ticket(session, make_deps(_config(Mode.LIVE)), "1001", now=NOW)
    session.commit()

    assert decision.status == DecisionStatus.UNSCORED
    assert decision.ces is None
    assert decision.result is None
    assert decision.error == "model returned no JSON"
    assert decision.written_to_source is False
    assert source.writes == []
    assert notifier.alerts == []


def test_llm_unavailable_propagates(
    session: Any, make_deps: Any, make_history: Any, source: Any, llm: Any
) -> None:
    source.add(make_history())
    llm.errors = [LLMUnavailable("timeout")]

    with pytest.raises(LLMUnavailable):
        process_ticket(session, make_deps(_config(Mode.LIVE)), "1001", now=NOW)
    session.rollback()

    assert session.scalars(select(Decision)).all() == []


def test_cooldown_uses_notifications_table(
    session: Any, make_deps: Any, make_history: Any, source: Any, notifier: Any
) -> None:
    source.add(make_history())
    deps = make_deps(_config(Mode.LIVE))

    process_ticket(session, deps, "1001", now=NOW)
    session.commit()
    assert len(notifier.alerts) == 1

    again = process_ticket(session, deps, "1001", now=NOW + timedelta(hours=1))
    session.commit()
    assert again.escalation_reason == "cooldown"
    assert len(notifier.alerts) == 1
    assert len(_notifications(session)) == 1

    # Cooldown is 12 hours by default.
    after = process_ticket(session, deps, "1001", now=NOW + timedelta(hours=13))
    session.commit()
    assert after.escalation_reason == "threshold"
    assert len(notifier.alerts) == 2
    assert len(_notifications(session)) == 2


def test_rescore_jump_within_cooldown_notifies_again(
    session: Any, make_deps: Any, make_history: Any, source: Any, notifier: Any
) -> None:
    # A heavy weight on repeated customer messages makes the second score jump.
    deps = make_deps(_config(Mode.LIVE, weights=Weights(customer_messages=3.0)))
    source.add(make_history())
    first = process_ticket(session, deps, "1001", now=NOW)
    session.commit()
    assert len(notifier.alerts) == 1

    source.add(
        make_history(
            [
                ("customer", "It will not pair.", 0),
                ("agent", "Please restart it.", 1),
                ("customer", "Restarted, still broken.", 2),
                ("agent", "Try another cable.", 2.5),
                ("customer", "Same problem.", 3.5),
            ]
        )
    )
    second = process_ticket(session, deps, "1001", now=NOW + timedelta(hours=1))
    session.commit()

    assert first.ces is not None and second.ces is not None
    assert second.ces - first.ces >= 1.0
    assert second.escalation_reason == "rescore"
    assert len(notifier.alerts) == 2
    rows = _notifications(session)
    assert [r.reason for r in rows] == ["threshold", "rescore"]
    assert rows[1].score == second.ces
