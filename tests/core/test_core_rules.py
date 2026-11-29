from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from effortlens.config import Escalation
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LastNotification,
    LLMLabels,
    ScoreResult,
    Signals,
)
from effortlens.core.rules import decide_escalation

NOW = datetime(2026, 11, 2, 21, 0, tzinfo=UTC)


def result(
    ces: float,
    *,
    category: Category = Category.HARDWARE,
    impact: BusinessImpact = BusinessImpact.NONE,
    uncertain: bool = False,
) -> ScoreResult:
    return ScoreResult(
        ticket_id="1",
        ces=ces,
        breakdown={"base": ces},
        signals=Signals(),
        labels=LLMLabels(
            category=category,
            business_impact=impact,
            frustration=0,
            customer_repeating_info=False,
            confidence=0.5 if uncertain else 0.9,
            reason="test",
        ),
        uncertain=uncertain,
        model="fake",
        prompt_version="v1",
    )


@pytest.fixture
def esc() -> Escalation:
    return Escalation.model_validate(
        {
            "routes": {"billing": "#support-billing", "hardware": "#support-hardware"},
            "default_channel": "#support-leads",
            "always_notify": [{"business_impact": "blocked", "channel": "#support-urgent"}],
        }
    )


def last(hours_ago: float, score: float) -> LastNotification:
    return LastNotification(sent_at=NOW - timedelta(hours=hours_ago), score=score)


def test_below_threshold(esc: Escalation) -> None:
    d = decide_escalation(result(4.99), esc, None, NOW)
    assert d.notify is False
    assert d.reason == "below_threshold"
    assert d.channels == []


def test_exactly_threshold_notifies(esc: Escalation) -> None:
    d = decide_escalation(result(5.0), esc, None, NOW)
    assert d.notify is True
    assert d.reason == "threshold"
    assert d.channels == ["#support-hardware"]


def test_unrouted_category_uses_default_channel(esc: Escalation) -> None:
    d = decide_escalation(result(6.0, category=Category.SOFTWARE), esc, None, NOW)
    assert d.channels == ["#support-leads"]


def test_always_notify_below_threshold(esc: Escalation) -> None:
    d = decide_escalation(result(3.0, impact=BusinessImpact.BLOCKED), esc, None, NOW)
    assert d.notify is True
    assert d.reason == "always_notify"
    assert d.channels == ["#support-urgent"]


def test_always_notify_channels_come_first(esc: Escalation) -> None:
    d = decide_escalation(result(6.0, impact=BusinessImpact.BLOCKED), esc, None, NOW)
    assert d.reason == "threshold"
    assert d.channels == ["#support-urgent", "#support-hardware"]


def test_channels_are_deduplicated() -> None:
    esc = Escalation.model_validate(
        {
            "routes": {"hardware": "#support-urgent"},
            "always_notify": [
                {"business_impact": "blocked", "channel": "#support-urgent"},
                {"business_impact": "blocked", "channel": "#support-urgent"},
            ],
        }
    )
    d = decide_escalation(result(6.0, impact=BusinessImpact.BLOCKED), esc, None, NOW)
    assert d.channels == ["#support-urgent"]


def test_always_notify_only_matches_its_impact(esc: Escalation) -> None:
    d = decide_escalation(result(3.0, impact=BusinessImpact.DEGRADED), esc, None, NOW)
    assert d.notify is False
    assert d.reason == "below_threshold"


def test_uncertain_never_notifies(esc: Escalation) -> None:
    d = decide_escalation(
        result(7.0, impact=BusinessImpact.BLOCKED, uncertain=True), esc, None, NOW
    )
    assert d.notify is False
    assert d.reason == "uncertain"
    assert d.channels == []


def test_cooldown_blocks_repeat_alert(esc: Escalation) -> None:
    d = decide_escalation(result(6.0), esc, last(1, 5.5), NOW)
    assert d.notify is False
    assert d.reason == "cooldown"


def test_cooldown_just_inside_window(esc: Escalation) -> None:
    d = decide_escalation(result(6.0), esc, last(11.99, 6.0), NOW)
    assert d.reason == "cooldown"


def test_cooldown_exactly_elapsed_notifies(esc: Escalation) -> None:
    d = decide_escalation(result(6.0), esc, last(12, 6.0), NOW)
    assert d.notify is True
    assert d.reason == "threshold"


def test_rescore_exactly_delta_notifies(esc: Escalation) -> None:
    d = decide_escalation(result(6.3), esc, last(1, 5.3), NOW)
    assert d.notify is True
    assert d.reason == "rescore"
    assert d.channels == ["#support-hardware"]


def test_rescore_just_below_delta_is_cooldown(esc: Escalation) -> None:
    d = decide_escalation(result(6.29), esc, last(1, 5.3), NOW)
    assert d.notify is False
    assert d.reason == "cooldown"


def test_cooldown_applies_to_always_notify(esc: Escalation) -> None:
    d = decide_escalation(result(3.0, impact=BusinessImpact.BLOCKED), esc, last(2, 3.0), NOW)
    assert d.reason == "cooldown"


def test_below_threshold_wins_over_cooldown(esc: Escalation) -> None:
    d = decide_escalation(result(2.0), esc, last(1, 1.0), NOW)
    assert d.reason == "below_threshold"


def test_last_alert_outside_cooldown_uses_always_notify_reason(esc: Escalation) -> None:
    d = decide_escalation(result(3.0, impact=BusinessImpact.BLOCKED), esc, last(48, 6.0), NOW)
    assert d.notify is True
    assert d.reason == "always_notify"
