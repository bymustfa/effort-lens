"""Replaying stored decisions under another config."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from effortlens.config import AppConfig, Escalation
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LabelResult,
    LLMLabels,
    Signals,
)
from effortlens.core.scoring import compute_score
from effortlens.core.simulate import (
    StoredDecision,
    alerts_by_channel,
    compare,
    replay,
)

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def _result(
    ticket_id: str = "T1",
    *,
    impact: BusinessImpact = BusinessImpact.BLOCKED,
    category: Category = Category.BILLING,
    messages: int = 3,
    confidence: float = 0.9,
) -> dict[str, Any]:
    label = LabelResult(
        labels=LLMLabels(
            category=category,
            business_impact=impact,
            frustration=2,
            customer_repeating_info=False,
            confidence=confidence,
            reason="r",
        ),
        model="m",
        prompt_version="v1",
    )
    scored = compute_score(ticket_id, Signals(customer_message_count=messages), label, AppConfig())
    return scored.model_dump(mode="json")


def _stored(
    id_: int,
    *,
    ticket_id: str = "T1",
    hours: float = 0,
    status: str = "scored",
    result: dict[str, Any] | None = None,
) -> StoredDecision:
    return StoredDecision(
        id=id_,
        ticket_id=ticket_id,
        status=status,
        created_at=T0 + timedelta(hours=hours),
        result=result if result is not None else _result(ticket_id),
    )


def _config(**escalation: Any) -> AppConfig:
    return AppConfig(escalation=Escalation(**escalation))


def test_replay_matches_stored_score_under_same_config() -> None:
    stored = _stored(1)
    out = replay([stored], AppConfig())
    assert out.outcomes[1].ces == stored.result["ces"]  # type: ignore[index]
    assert out.outcomes[1].notify is True
    assert out.outcomes[1].channels == ("#support-leads",)


def test_skips_unscored_and_missing_or_broken_result() -> None:
    decisions = [
        _stored(1, status="unscored", result={}),
        StoredDecision(2, "T1", "scored", T0, None),
        StoredDecision(3, "T1", "scored", T0, {"nonsense": True}),
        _stored(4),
    ]
    out = replay(decisions, AppConfig())
    assert list(out.outcomes) == [4]
    assert out.skipped_unscored == 1
    assert out.skipped_no_result == 2


def test_threshold_change_flips_alert() -> None:
    decisions = [_stored(1)]
    before = replay(decisions, AppConfig())
    after = replay(decisions, _config(threshold=7.0))
    diff = compare(before, after)
    assert diff.no_longer_alerting == 1
    assert diff.newly_alerting == 0
    assert diff.alerts_before == 1
    assert diff.alerts_after == 0
    assert diff.tickets_changed == 1
    assert diff.changes[0].after.reason == "below_threshold"

    reverse = compare(after, before)
    assert reverse.newly_alerting == 1


def test_weight_change_changes_score() -> None:
    cfg = AppConfig()
    heavier = cfg.model_copy(
        update={"weights": cfg.weights.model_copy(update={"customer_messages": 3.0})}
    )
    diff = compare(replay([_stored(1)], cfg), replay([_stored(1)], heavier))
    assert diff.score_changed == 1
    assert diff.changes[0].after.ces > diff.changes[0].before.ces


def test_cooldown_is_replayed_per_ticket() -> None:
    decisions = [_stored(1, hours=0), _stored(2, hours=1), _stored(3, ticket_id="T2", hours=1)]
    out = replay(decisions, AppConfig())
    assert out.outcomes[1].notify is True
    assert out.outcomes[2].notify is False
    assert out.outcomes[2].reason == "cooldown"
    # Another ticket has its own cooldown.
    assert out.outcomes[3].notify is True

    no_cooldown = replay(decisions, _config(cooldown_hours=0.0))
    assert no_cooldown.outcomes[2].notify is True
    diff = compare(out, no_cooldown)
    assert diff.newly_alerting == 1


def test_replay_orders_by_time_not_input_order() -> None:
    late, early = _stored(2, hours=5), _stored(1, hours=0)
    out = replay([late, early], AppConfig())
    assert out.outcomes[1].notify is True
    assert out.outcomes[2].notify is False


def test_route_change_is_a_channel_change() -> None:
    before = replay([_stored(1)], AppConfig())
    after = replay([_stored(1)], _config(routes={"billing": "#billing"}))
    diff = compare(before, after)
    assert diff.channels_changed == 1
    assert diff.newly_alerting == 0
    assert diff.changes[0].after.channels == ("#billing",)


def test_alerts_by_channel_counts_each_channel() -> None:
    cfg = _config(
        routes={"billing": "#billing"},
        always_notify=[{"business_impact": "blocked", "channel": "#oncall"}],  # type: ignore[list-item]
        cooldown_hours=0.0,
    )
    out = replay([_stored(1, hours=0), _stored(2, hours=1)], cfg)
    assert alerts_by_channel(out) == {"#billing": 2, "#oncall": 2}


def test_unchanged_config_has_no_changes() -> None:
    diff = compare(replay([_stored(1)], AppConfig()), replay([_stored(1)], AppConfig()))
    assert diff.changes == []
    assert diff.evaluated == 1
