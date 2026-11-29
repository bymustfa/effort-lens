"""The two scenarios from the project brief, end to end through the core."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from effortlens.config import load_config
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LabelResult,
    LLMLabels,
    TicketHistory,
)
from effortlens.core.rules import decide_escalation
from effortlens.core.scoring import compute_score
from effortlens.core.signals import extract_signals

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
CONFIG = load_config(Path(__file__).resolve().parents[2] / "config.example.yaml")


def _label(category: Category, impact: BusinessImpact, frustration: int) -> LabelResult:
    return LabelResult(
        labels=LLMLabels(
            category=category,
            business_impact=impact,
            frustration=frustration,
            customer_repeating_info=False,
            confidence=0.9,
            reason="test",
        ),
        model="fake",
        prompt_version="v1",
    )


def test_first_time_single_message_stays_low(make_history: Callable[..., TicketHistory]) -> None:
    h = make_history([("customer", "How do I change my invoice address?")])
    signals = extract_signals(h, T0 + timedelta(hours=1))
    result = compute_score(
        h.ticket_id, signals, _label(Category.BILLING, BusinessImpact.NONE, 0), CONFIG
    )
    decision = decide_escalation(result, CONFIG.escalation, None, T0 + timedelta(hours=1))

    assert result.ces < 3.0
    assert decision.notify is False
    assert decision.reason == "below_threshold"


def test_third_message_two_transfers_blocked_hardware_escalates(
    make_history: Callable[..., TicketHistory],
) -> None:
    h = make_history(
        [
            ("customer", "The card reader will not pair."),
            ("agent", "Please restart it."),
            ("customer", "Restarted, still nothing."),
            ("agent", "Moving you to the hardware team."),
            ("customer", "Third time now. We cannot take payments."),
        ],
        transfers=[T0 + timedelta(hours=1), T0 + timedelta(hours=3)],
    )
    now = T0 + timedelta(hours=5)
    signals = extract_signals(h, now)
    result = compute_score(
        h.ticket_id, signals, _label(Category.HARDWARE, BusinessImpact.BLOCKED, 1), CONFIG
    )
    decision = decide_escalation(result, CONFIG.escalation, None, now)

    assert signals.customer_message_count == 3
    assert signals.transfer_count == 2
    # 1 base + 1.5 messages + 1.5 transfers + 2 blocked + 0.5 frustration
    assert result.ces == 6.5
    assert result.ces >= 5.0
    assert decision.notify is True
    assert decision.reason == "threshold"
    assert set(decision.channels) == {"#support-hardware", "#support-urgent"}
    assert decision.channels == ["#support-urgent", "#support-hardware"]
