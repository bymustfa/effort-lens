"""Turn signals (layer A) and model labels (layer B) into a CES.

See docs/scoring.md for the formula and the meaning of each weight.
"""

from __future__ import annotations

from effortlens.config import AppConfig
from effortlens.core.models import LabelResult, ScoreResult, Signals

BASE_SCORE = 1.0
MAX_SCORE = 7.0


def compute_score(
    ticket_id: str, signals: Signals, label: LabelResult, config: AppConfig
) -> ScoreResult:
    w = config.weights
    labels = label.labels
    breakdown: dict[str, float] = {
        "base": BASE_SCORE,
        "customer_messages": (
            w.customer_messages
            if signals.customer_message_count >= w.customer_messages_min
            else 0.0
        ),
        "transfers": min(w.transfer_each * signals.transfer_count, w.transfer_max),
        "repeat_topic": w.repeat_topic_30d if signals.repeat_topic_30d else 0.0,
        "reopen": w.reopen if signals.reopened else 0.0,
        "channel_switch": w.channel_switch if signals.channel_switch else 0.0,
        "wait": w.wait if signals.max_wait_hours > w.wait_hours_min else 0.0,
        "impact": w.impact.get(labels.business_impact, 0.0),
        "frustration": w.frustration_each * labels.frustration,
        "repeating_info": w.repeating_info if labels.customer_repeating_info else 0.0,
    }
    total = sum(breakdown.values())
    # The lower clamp only matters if someone configures negative weights.
    ces = round(max(BASE_SCORE, min(MAX_SCORE, total)), 2)
    return ScoreResult(
        ticket_id=ticket_id,
        ces=ces,
        breakdown=breakdown,
        signals=signals,
        labels=labels,
        uncertain=labels.confidence < config.escalation.min_confidence,
        model=label.model,
        prompt_version=label.prompt_version,
    )
