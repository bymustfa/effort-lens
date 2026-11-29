"""Database tables. PostgreSQL only: the queue relies on SKIP LOCKED."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class JobStatus:
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    # Stopped by a person before it ran. Never retried.
    CANCELLED = "cancelled"


class JobKind:
    SCORE = "score"
    EVAL = "eval"
    NOTIFY = "notify"


class Role:
    """Web UI roles, lowest first. Each role can do everything the ones before it can."""

    VIEWER = "viewer"
    LEAD = "lead"
    ADMIN = "admin"
    DEVELOPER = "developer"

    ORDER: tuple[str, ...] = (VIEWER, LEAD, ADMIN, DEVELOPER)

    @classmethod
    def rank(cls, role: str) -> int:
        """Position in ORDER; unknown roles rank below viewer."""
        return cls.ORDER.index(role) if role in cls.ORDER else -1


class DecisionStatus:
    SCORED = "scored"
    # The model never produced valid labels. No score, no escalation.
    UNSCORED = "unscored"


class Job(Base):
    """One unit of background work. Idempotent on (ticket_id, event_id).

    `kind` picks the handler: "score" (one ticket), "eval" (a backtest run,
    no ticket) or "notify" (send the alert for an existing decision).
    `payload` carries handler arguments and never ticket text.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("ticket_id", "event_id", name="uq_jobs_ticket_event"),
        Index("ix_jobs_claim", "status", "run_after"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(
        String(16), default=JobKind.SCORE, server_default=JobKind.SCORE
    )
    # Null only for jobs that are not about one ticket (eval).
    ticket_id: Mapped[str | None] = mapped_column(String(64))
    event_id: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.PENDING)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Decision(Base):
    """One scoring outcome. Append-only: a rescore adds a new row."""

    __tablename__ = "decisions"
    __table_args__ = (Index("ix_decisions_ticket_created", "ticket_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))
    ticket_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=DecisionStatus.SCORED)
    mode: Mapped[str] = mapped_column(String(16))
    # Null when status is "unscored".
    ces: Mapped[float | None] = mapped_column(Float)
    uncertain: Mapped[bool] = mapped_column(Boolean, default=False)
    category: Mapped[str | None] = mapped_column(String(32))
    business_impact: Mapped[str | None] = mapped_column(String(16))
    confidence: Mapped[float | None] = mapped_column(Float)
    reason: Mapped[str | None] = mapped_column(Text)
    # Full ScoreResult as JSON (signals, labels, breakdown).
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    written_to_source: Mapped[bool] = mapped_column(Boolean, default=False)
    # Why the ticket did or did not escalate (EscalationDecision.reason).
    escalation_reason: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Correction(Base):
    """A human changed a score. Kept forever: this is the future training set."""

    __tablename__ = "corrections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    decision_id: Mapped[int] = mapped_column(ForeignKey("decisions.id"))
    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    old_score: Mapped[float] = mapped_column(Float)
    new_score: Mapped[float] = mapped_column(Float)
    corrected_by: Mapped[str] = mapped_column(String(128))
    # Where the correction came from, e.g. "slack" or "web".
    origin: Mapped[str] = mapped_column(String(32))
    # Optional free text from the person who corrected it.
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    """An alert that was actually sent. Drives cooldown and rescore rules."""

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_ticket_created", "ticket_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    decision_id: Mapped[int] = mapped_column(ForeignKey("decisions.id"))
    ticket_id: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(128))
    message_ref: Mapped[str | None] = mapped_column(String(128))
    score: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    """A person who signed in to the web UI with Slack."""

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("slack_user_id", name="uq_users_slack_user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slack_user_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default=Role.VIEWER)
    # UI language, "en" or "tr".
    locale: Mapped[str] = mapped_column(String(8), default="en")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Bumped on logout: session cookies carry the epoch they were issued with.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Setting(Base):
    """The single row of runtime settings that override config.yaml.

    `data` holds only the editable parts (mode, weights, escalation) in the
    same shape as AppConfig. `version` goes up on every save so workers
    notice the change.
    """

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuditLog(Base):
    """Who changed what. Settings, mode, roles and unmasked views land here."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_action_created", "action", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(128))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GoldLabel(Base):
    """A human's reference label for one ticket, used by evaluation runs."""

    __tablename__ = "gold_labels"
    __table_args__ = (
        UniqueConstraint("ticket_id", "labeler", name="uq_gold_labels_ticket_labeler"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    labeler: Mapped[str] = mapped_column(String(128))
    # "low", "medium" or "high".
    effort: Mapped[str] = mapped_column(String(8))
    score: Mapped[float | None] = mapped_column(Float)
    category: Mapped[str | None] = mapped_column(String(32))
    business_impact: Mapped[str | None] = mapped_column(String(16))
    # The decision the labeler was looking at, if any.
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvalRunStatus:
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class EvalRun(Base):
    """One backtest, started from the UI or imported from a JSON report."""

    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default=EvalRunStatus.PENDING)
    # "demo", "gold" or "import:<file name>".
    dataset: Mapped[str] = mapped_column(String(128))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    runs: Mapped[int] = mapped_column(Integer, default=1)
    tickets: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    # eval.report.to_json output once done.
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
