"""A notifier that prints alerts. Used by the demo and in tests."""

from __future__ import annotations

import sys
from typing import TextIO

from effortlens.adapters.notifiers.blocks import breakdown_lines, format_score, reason_text
from effortlens.core.models import Alert


class ConsoleNotifier:
    def __init__(self, stream: TextIO | None = None) -> None:
        self._stream = stream
        self.sent: list[Alert] = []

    def notify(self, alert: Alert) -> str | None:
        self.sent.append(alert)
        result = alert.result
        labels = result.labels
        lines = [
            f"[{alert.channel}] Effort {format_score(result.ces)} / 7  {alert.subject}",
            f"  ticket {result.ticket_id}" + (f"  {alert.ticket_url}" if alert.ticket_url else ""),
            f"  {labels.category.value}  impact: {labels.business_impact.value}"
            f"  confidence {labels.confidence:.0%}"
            + ("  (low confidence)" if result.uncertain else ""),
            f"  {labels.reason}",
            *(f"  - {line}" for line in breakdown_lines(result)),
            f"  sent because the {reason_text(alert.reason)}",
        ]
        print("\n".join(lines), file=self._stream or sys.stdout, flush=True)
        return None
