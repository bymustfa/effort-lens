"""Load and check an evaluation dataset: tickets plus gold labels.

Two JSONL files, one object per line:

- tickets: one `TicketHistory` per line (`TicketHistory.model_dump_json()`).
- labels:  one `GoldLabel` per line, joined to the tickets by `ticket_id`.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from effortlens.core.models import BusinessImpact, Category, TicketHistory

DEFAULT_TICKETS = Path("data/demo/tickets.jsonl")
DEFAULT_LABELS = Path("data/demo/labels.jsonl")

Effort = Literal["low", "medium", "high"]


class GoldLabel(BaseModel):
    """What a ticket should have been scored as."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ticket_id: str
    # "high" is the class the alerting is measured on.
    effort: Effort
    gold_ces: int = Field(ge=1, le=7)
    # Optional for your own data: tickets without them are left out of
    # category accuracy and the confusion matrix.
    category: Category | None = None
    business_impact: BusinessImpact | None = None
    scenario: str = "custom"
    language: str = "en"
    hard_case: bool = False

    @property
    def is_high(self) -> bool:
        return self.effort == "high"


class DatasetError(ValueError):
    pass


def load_tickets(path: str | Path) -> list[TicketHistory]:
    return [TicketHistory.model_validate_json(line) for line in _lines(path)]


def load_labels(path: str | Path) -> list[GoldLabel]:
    return [GoldLabel.model_validate_json(line) for line in _lines(path)]


def validate_dataset(tickets: Iterable[TicketHistory], labels: Iterable[GoldLabel]) -> None:
    """Raise DatasetError unless ids are unique and every ticket has exactly one label."""
    ticket_ids = [t.ticket_id for t in tickets]
    label_ids = [g.ticket_id for g in labels]
    problems: list[str] = []
    for kind, ids in (("ticket", ticket_ids), ("label", label_ids)):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            problems.append(f"duplicate {kind} ids: {_preview(dupes)}")
    missing = sorted(set(ticket_ids) - set(label_ids))
    if missing:
        problems.append(f"tickets without a label: {_preview(missing)}")
    orphans = sorted(set(label_ids) - set(ticket_ids))
    if orphans:
        problems.append(f"labels without a ticket: {_preview(orphans)}")
    if problems:
        raise DatasetError("; ".join(problems))


def load_dataset(
    tickets_path: str | Path = DEFAULT_TICKETS, labels_path: str | Path = DEFAULT_LABELS
) -> tuple[list[TicketHistory], list[GoldLabel]]:
    """Load both files, validate them, and return labels in ticket order."""
    tickets = load_tickets(tickets_path)
    labels = load_labels(labels_path)
    validate_dataset(tickets, labels)
    by_id = {g.ticket_id: g for g in labels}
    return tickets, [by_id[t.ticket_id] for t in tickets]


def _lines(path: str | Path) -> list[str]:
    text = Path(path).read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.strip()]


def _preview(ids: list[str], n: int = 5) -> str:
    more = f" (+{len(ids) - n} more)" if len(ids) > n else ""
    return ", ".join(ids[:n]) + more
