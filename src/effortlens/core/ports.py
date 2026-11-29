"""The three seams of the system.

The core and the worker depend on these protocols only. Zendesk, Slack and
the model providers live behind them in `effortlens.adapters`.

All methods are synchronous and may block on the network. Failures that are
worth retrying raise a subclass of `RetryableError`.
"""

from __future__ import annotations

from typing import Protocol

from effortlens.core.models import Alert, LabelResult, ScoreResult, TicketHistory


class TicketSource(Protocol):
    def fetch_history(self, ticket_id: str) -> TicketHistory:
        """Return the full history of one ticket.

        Raises TicketNotFound, or SourceUnavailable when a retry may help.
        """
        ...

    def write_score(self, history: TicketHistory, result: ScoreResult) -> None:
        """Record a score on the ticket: fields, tags and an internal note.

        Must be safe to call twice with the same result.
        """
        ...

    def write_correction(
        self, ticket_id: str, *, old_score: float, new_score: float, corrected_by: str
    ) -> None:
        """Overwrite the score after a human corrected it."""
        ...


class Notifier(Protocol):
    def notify(self, alert: Alert) -> str | None:
        """Post one alert. Return a reference to the message, if there is one.

        Raises NotifierUnavailable when a retry may help.
        """
        ...


class LLMClient(Protocol):
    def label(self, history: TicketHistory) -> LabelResult:
        """Judge one ticket. The history is already PII-masked.

        Raises LLMUnavailable when a retry may help, LLMInvalidOutput when
        the model keeps returning something that is not valid labels.
        """
        ...
