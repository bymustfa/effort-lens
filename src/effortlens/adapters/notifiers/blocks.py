"""Block Kit layout for one alert.

The message carries the decision id in its action values and block id, so
the action handlers need no other state to apply a correction.
"""

from __future__ import annotations

from typing import Any

from effortlens.core.models import Alert, ScoreResult

ACTIONS_BLOCK_PREFIX = "effortlens"
CONFIRM_ACTION_ID = "effortlens_confirm"
CORRECT_ACTION_ID = "effortlens_correct"

MAX_SUBJECT_CHARS = 150

_REASONS = {
    "threshold": "score reached the alert threshold",
    "always_notify": "matches an always-notify rule",
    "rescore": "score rose since the last alert",
}


def escape_mrkdwn(text: str) -> str:
    """Escape the three characters Slack treats as control characters.

    This also stops user text from producing mentions such as <!channel>.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def format_score(score: float) -> str:
    """5.8 -> "5.8", 3.0 -> "3"."""
    return f"{score:.1f}".removesuffix(".0")


def _truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _link(url: str, text: str) -> str:
    # The URL sits inside <...|...>, so it must not contain those delimiters.
    safe_url = url.replace("|", "%7C").replace("<", "%3C").replace(">", "%3E")
    return f"<{safe_url}|{text}>"


def breakdown_label(key: str, result: ScoreResult) -> str:
    signals = result.signals
    labels = result.labels
    match key:
        case "customer_messages":
            return f"{signals.customer_message_count} customer messages"
        case "transfers" | "transfer":
            return f"{signals.transfer_count} transfers"
        case "repeat_topic_30d" | "repeat_topic":
            return "Same topic again within 30 days"
        case "reopen" | "reopened":
            return "Reopened"
        case "channel_switch":
            return "Switched channels"
        case "wait" | "max_wait":
            return f"Waited {signals.max_wait_hours:.0f}h for a reply"
        case "impact" | "business_impact":
            return f"Business impact: {labels.business_impact.value}"
        case "frustration":
            return f"Frustration {labels.frustration}/3"
        case "repeating_info" | "customer_repeating_info":
            return "Customer repeating information"
        case _:
            return key.replace("_", " ").capitalize()


def breakdown_lines(result: ScoreResult) -> list[str]:
    """Human-readable lines for the non-zero rules, the base point left out."""
    lines = []
    for key, points in result.breakdown.items():
        if key == "base" or points == 0:
            continue
        lines.append(f"{breakdown_label(key, result)} {points:+.1f}")
    return lines


def reason_text(reason: str) -> str:
    return _REASONS.get(reason, reason.replace("_", " "))


def details_url(base_url: str, decision_id: int) -> str:
    """Permanent web UI address of one decision."""
    return f"{base_url.rstrip('/')}/decisions/{decision_id}"


def build_alert_blocks(alert: Alert, base_url: str | None = None) -> list[dict[str, Any]]:
    """`base_url` is `config.ui.base_url`; with it the alert links to its decision page."""
    result = alert.result
    labels = result.labels
    subject = escape_mrkdwn(_truncate(alert.subject, MAX_SUBJECT_CHARS)) or "(no subject)"
    title = _link(alert.ticket_url, subject) if alert.ticket_url else subject
    headline = f"*Effort {format_score(result.ces)} / 7*  ·  {title}"
    if result.uncertain:
        headline += "  _(low confidence)_"

    facts = (
        f"{labels.category.value.capitalize()}  ·  impact: {labels.business_impact.value}"
        f"  ·  confidence {labels.confidence:.0%}  ·  ticket {escape_mrkdwn(result.ticket_id)}"
    )

    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": headline}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": facts}]},
    ]
    if labels.reason.strip():
        reason = escape_mrkdwn(_truncate(labels.reason, 600))
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"> {reason}"}})

    lines = breakdown_lines(result)
    why = f"Sent because the {escape_mrkdwn(reason_text(alert.reason))}"
    if base_url:
        why += "  ·  " + _link(details_url(base_url, alert.decision_id), "Details")
    context_text = ("\n".join(f"• {line}" for line in lines) + "\n" + why) if lines else why
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": context_text}]})

    decision = str(alert.decision_id)
    blocks.append(
        {
            "type": "actions",
            "block_id": f"{ACTIONS_BLOCK_PREFIX}:{decision}",
            "elements": [
                {
                    "type": "button",
                    "action_id": CONFIRM_ACTION_ID,
                    "text": {"type": "plain_text", "text": "Score looks right"},
                    "value": decision,
                },
                {
                    "type": "static_select",
                    "action_id": CORRECT_ACTION_ID,
                    "placeholder": {"type": "plain_text", "text": "Correct score"},
                    "options": [
                        {
                            "text": {"type": "plain_text", "text": str(n)},
                            "value": f"{decision}:{n}",
                        }
                        for n in range(1, 8)
                    ],
                },
            ],
        }
    )
    return blocks


def alert_text(alert: Alert) -> str:
    """Fallback text for notifications and clients that cannot show blocks."""
    subject = escape_mrkdwn(_truncate(alert.subject, MAX_SUBJECT_CHARS)) or "(no subject)"
    text = f"Effort {format_score(alert.result.ces)} / 7: {subject}"
    if alert.ticket_url:
        text += f" ({alert.ticket_url})"
    return text
