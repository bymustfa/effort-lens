"""Shared data types. Every module talks to the others through these.

Nothing in this file does I/O. Adapters turn vendor payloads into these
types; the core only ever sees these types.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Mode(StrEnum):
    """How far a score is allowed to travel.

    dry-run: score and store the decision, write nothing outside the database.
    shadow:  also write the score back to the ticket source, never notify.
    live:    write back and notify.
    """

    DRY_RUN = "dry-run"
    SHADOW = "shadow"
    LIVE = "live"


class Category(StrEnum):
    BILLING = "billing"
    HARDWARE = "hardware"
    ONBOARDING = "onboarding"
    SOFTWARE = "software"
    OTHER = "other"


class BusinessImpact(StrEnum):
    NONE = "none"
    DEGRADED = "degraded"
    BLOCKED = "blocked"


class AuthorRole(StrEnum):
    CUSTOMER = "customer"
    AGENT = "agent"
    SYSTEM = "system"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Comment(_Frozen):
    id: str
    author_role: AuthorRole
    body: str
    created_at: datetime
    public: bool = True
    # Channel this message arrived through ("email", "chat", "phone", "web"...).
    channel: str | None = None


class PreviousTicket(_Frozen):
    """Another ticket from the same requester, opened before this one."""

    id: str
    subject: str
    created_at: datetime


class TicketHistory(_Frozen):
    """Everything the scorer needs to know about one ticket.

    All datetimes are timezone-aware UTC. `comments` is sorted oldest first.
    """

    ticket_id: str
    subject: str
    status: str = "open"
    created_at: datetime
    requester_id: str | None = None
    url: str | None = None
    comments: list[Comment] = Field(default_factory=list)
    # One entry per time the ticket moved to a different group or assignee team.
    transfers: list[datetime] = Field(default_factory=list)
    # One entry per time a solved or closed ticket was opened again.
    reopens: list[datetime] = Field(default_factory=list)
    # Tickets from the same requester in the 30 days before `created_at`.
    previous_tickets: list[PreviousTicket] = Field(default_factory=list)


class Signals(_Frozen):
    """Layer A: facts counted from the ticket history, no model involved."""

    customer_message_count: int = 0
    transfer_count: int = 0
    repeat_topic_30d: bool = False
    reopened: bool = False
    channel_switch: bool = False
    # Longest time a customer message waited for the next public agent reply
    # (or until now, if it is still unanswered).
    max_wait_hours: float = 0.0


class LLMLabels(_Frozen):
    """Layer B: what the language model is asked to judge."""

    category: Category
    business_impact: BusinessImpact
    frustration: int = Field(ge=0, le=3)
    customer_repeating_info: bool
    confidence: float = Field(ge=0.0, le=1.0)
    # At most two sentences, written for a support lead.
    reason: str = Field(max_length=600)


class LabelResult(_Frozen):
    """Labels plus the bookkeeping needed for cost and consistency reports."""

    labels: LLMLabels
    model: str
    prompt_version: str
    latency_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


class ScoreResult(_Frozen):
    """The final decision for one ticket at one point in time."""

    ticket_id: str
    # Customer Effort Score, 1.0 (effortless) to 7.0 (very high effort).
    ces: float = Field(ge=1.0, le=7.0)
    # Points per rule, e.g. {"base": 1.0, "customer_messages": 1.5, ...}.
    # The values sum to the uncapped score.
    breakdown: dict[str, float]
    signals: Signals
    labels: LLMLabels
    # True when label confidence is below the configured floor. An uncertain
    # ticket is still scored and stored, but it never escalates on its own.
    uncertain: bool
    model: str
    prompt_version: str


class LastNotification(_Frozen):
    """The most recent alert already sent for a ticket."""

    sent_at: datetime
    score: float


class EscalationDecision(_Frozen):
    notify: bool
    channels: list[str] = Field(default_factory=list)
    # Short machine-readable reason: "below_threshold", "uncertain",
    # "cooldown", "threshold", "always_notify", "rescore".
    reason: str


class Alert(_Frozen):
    """What a notifier needs to post one message."""

    decision_id: int
    channel: str
    subject: str
    ticket_url: str | None = None
    result: ScoreResult
    reason: str
