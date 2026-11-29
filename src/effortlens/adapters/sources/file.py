"""A TicketSource backed by a JSONL file. Used by the demo, tests and backtests.

Each non-empty line is one TicketHistory JSON object. Writes are kept in
memory (`self.writes`) and, if `out_path` is given, appended to that file as
JSON lines. The input file is never modified.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from effortlens.core.errors import TicketNotFound
from effortlens.core.models import ScoreResult, TicketHistory


class FileSource:
    def __init__(self, path: str | Path, *, out_path: str | Path | None = None) -> None:
        self.path = Path(path)
        self.out_path = Path(out_path) if out_path is not None else None
        self.writes: list[dict[str, Any]] = []
        self._tickets: dict[str, TicketHistory] = {}
        with self.path.open(encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, start=1):
                if not line.strip():
                    continue
                try:
                    history = TicketHistory.model_validate_json(line)
                except ValueError as exc:
                    raise ValueError(f"{self.path}:{lineno}: not a valid ticket: {exc}") from exc
                # A later line for the same ticket replaces the earlier one.
                self._tickets[history.ticket_id] = history

    def ticket_ids(self) -> list[str]:
        return list(self._tickets)

    def all(self) -> list[TicketHistory]:
        return list(self._tickets.values())

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        try:
            return self._tickets[str(ticket_id)]
        except KeyError:
            raise TicketNotFound(f"Ticket {ticket_id} is not in {self.path}") from None

    def write_score(self, history: TicketHistory, result: ScoreResult) -> None:
        self._record(
            {
                "type": "score",
                "ticket_id": history.ticket_id,
                "ces": result.ces,
                "category": result.labels.category.value,
                "business_impact": result.labels.business_impact.value,
                "confidence": result.labels.confidence,
                "uncertain": result.uncertain,
                "breakdown": dict(result.breakdown),
                "reason": result.labels.reason,
                "model": result.model,
                "prompt_version": result.prompt_version,
            }
        )

    def write_correction(
        self, ticket_id: str, *, old_score: float, new_score: float, corrected_by: str
    ) -> None:
        self._record(
            {
                "type": "correction",
                "ticket_id": str(ticket_id),
                "old_score": old_score,
                "new_score": new_score,
                "corrected_by": corrected_by,
            }
        )

    def _record(self, record: dict[str, Any]) -> None:
        self.writes.append(record)
        if self.out_path is not None:
            self.out_path.parent.mkdir(parents=True, exist_ok=True)
            with self.out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
