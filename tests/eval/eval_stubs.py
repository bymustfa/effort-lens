"""A stub labeler and a tiny dataset for the backtest and report tests."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import (
    AuthorRole,
    BusinessImpact,
    Category,
    Comment,
    LabelResult,
    LLMLabels,
    TicketHistory,
)
from effortlens.eval.dataset import GoldLabel

Dataset = tuple[list[TicketHistory], list[GoldLabel]]

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def make_ticket(ticket_id: str, body: str, customer_messages: int = 1) -> TicketHistory:
    comments = [
        Comment(
            id=f"{ticket_id}-c{i}",
            author_role=AuthorRole.CUSTOMER,
            body=body,
            created_at=T0 + timedelta(minutes=10 * i),
            channel="email",
        )
        for i in range(customer_messages)
    ]
    return TicketHistory(ticket_id=ticket_id, subject=body, created_at=T0, comments=comments)


def make_gold(ticket_id: str, effort: str, ces: int, category: Category, **kw: object) -> GoldLabel:
    return GoldLabel.model_validate(
        {"ticket_id": ticket_id, "effort": effort, "gold_ces": ces, "category": category, **kw}
    )


class StubLabeler:
    """Labels from keywords in the subject; can fail on demand."""

    model = "stub-model"
    prompt_version = "stub-v1"

    def __init__(self, unavailable_times: int = 0) -> None:
        self.unavailable_times = unavailable_times
        self.calls = 0
        self.seen: list[TicketHistory] = []
        self._lock = threading.Lock()

    def label(self, history: TicketHistory) -> LabelResult:
        with self._lock:
            self.calls += 1
            self.seen.append(history)
            if "flaky" in history.subject and self.unavailable_times > 0:
                self.unavailable_times -= 1
                raise LLMUnavailable("try again")
        if "garbage" in history.subject:
            raise LLMInvalidOutput("not json")
        if "down" in history.subject:
            labels = LLMLabels(
                category=Category.HARDWARE,
                business_impact=BusinessImpact.BLOCKED,
                frustration=3,
                customer_repeating_info=True,
                confidence=0.9,
                reason="Terminal down, customer blocked.",
            )
        else:
            labels = LLMLabels(
                category=Category.BILLING,
                business_impact=BusinessImpact.NONE,
                frustration=0,
                customer_repeating_info=False,
                confidence=0.5 if "vague" in history.subject else 0.9,
                reason="Simple question.",
            )
        return LabelResult(
            labels=labels,
            model=self.model,
            prompt_version=self.prompt_version,
            latency_ms=100,
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.002,
        )


def make_dataset() -> Dataset:
    tickets = [
        # 1 + 1.5 (3 messages) + 2 (blocked) + 1.5 (frustration) + 0.5 = 6.5
        make_ticket("t-down", "terminal down", customer_messages=3),
        make_ticket("t-invoice", "invoice copy"),
        make_ticket("t-vague", "vague"),
        make_ticket("t-garbage", "garbage"),
        make_ticket("t-missed", "printer jam"),
    ]
    labels = [
        make_gold("t-down", "high", 7, Category.HARDWARE, hard_case=False),
        make_gold("t-invoice", "low", 1, Category.BILLING),
        make_gold("t-vague", "low", 1, Category.OTHER, hard_case=True, scenario="vague_one_liner"),
        make_gold("t-garbage", "medium", 3, Category.SOFTWARE),
        make_gold("t-missed", "high", 6, Category.HARDWARE, language="tr"),
    ]
    return tickets, labels
