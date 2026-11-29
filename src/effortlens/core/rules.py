"""Decide whether a scored ticket should alert a support lead, and where."""

from __future__ import annotations

from datetime import datetime, timedelta

from effortlens.config import Escalation
from effortlens.core.models import EscalationDecision, LastNotification, ScoreResult


def decide_escalation(
    result: ScoreResult,
    escalation: Escalation,
    last: LastNotification | None,
    now: datetime,
) -> EscalationDecision:
    if result.uncertain:
        return EscalationDecision(notify=False, reason="uncertain")

    above = result.ces >= escalation.threshold
    channels: list[str] = []
    for rule in escalation.always_notify:
        if rule.business_impact == result.labels.business_impact:
            channels.append(rule.channel)
    if above:
        channels.append(escalation.routes.get(result.labels.category, escalation.default_channel))
    channels = list(dict.fromkeys(channels))
    if not channels:
        return EscalationDecision(notify=False, reason="below_threshold")

    if last is not None and now - last.sent_at < timedelta(hours=escalation.cooldown_hours):
        # Rounded so that e.g. 6.3 - 5.3 counts as a full 1.0 rise.
        if round(result.ces - last.score, 6) >= escalation.rescore_delta:
            return EscalationDecision(notify=True, channels=channels, reason="rescore")
        return EscalationDecision(notify=False, reason="cooldown")

    return EscalationDecision(
        notify=True, channels=channels, reason="threshold" if above else "always_notify"
    )
