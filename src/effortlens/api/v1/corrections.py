"""Human corrections, the uncertain-ticket queue, rescoring and the audit log."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Select, and_, case, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from effortlens.adapters.notifiers.corrections import (
    MAX_SCORE,
    MIN_SCORE,
    apply_correction,
    confirm_score,
    corrected_by_label,
)
from effortlens.api.auth import require_role
from effortlens.api.deps import get_config, get_session, get_source
from effortlens.api.v1.pagination import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    decode_cursor,
    encode_cursor,
    page_of,
    paginate,
)
from effortlens.api.v1.ratelimit import RateLimiter
from effortlens.api.v1.schemas import DecisionSummary, Page
from effortlens.config import AppConfig
from effortlens.core.errors import EffortLensError
from effortlens.core.models import BusinessImpact, Category
from effortlens.core.ports import TicketSource
from effortlens.db.models import AuditLog, Correction, Decision, JobKind, Role, User
from effortlens.settings_store import effective_config
from effortlens.worker.queue import enqueue

router = APIRouter(prefix="/corrections", tags=["corrections"])

MAX_NOTE = 2000
# The "normal" quick decision lands this far below the alert threshold.
NORMAL_MARGIN = 1.0
TOP_N = 5

LeadUser = Annotated[User, Depends(require_role(Role.LEAD))]
AdminUser = Annotated[User, Depends(require_role(Role.ADMIN))]
SessionDep = Annotated[Session, Depends(get_session)]

# Each rescore is a model call: cap it per user.
RESCORE_LIMIT = 20
_rescore_limiter = RateLimiter(RESCORE_LIMIT, 60, "rescores")
LimitParam = Annotated[int, Query(ge=1, le=MAX_LIMIT)]


# ---------------------------------------------------------------- schemas


class CorrectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    decision_id: int
    ticket_id: str
    old_score: float
    new_score: float
    corrected_by: str
    origin: str
    note: str | None
    created_at: datetime


class CorrectionIn(BaseModel):
    """Either a new score (1-7) or `confirm`: "the score is right"."""

    score: float | None = Field(default=None, ge=MIN_SCORE, le=MAX_SCORE)
    confirm: bool = False
    note: str | None = Field(default=None, max_length=MAX_NOTE)
    # The labels the person thinks are right. Kept in the audit log.
    category: Category | None = None
    business_impact: BusinessImpact | None = None

    @model_validator(mode="after")
    def _one_of_score_or_confirm(self) -> Self:
        if self.confirm == (self.score is not None):
            raise ValueError("Send either score or confirm=true")
        return self


class ResolveIn(BaseModel):
    """A quick decision on an uncertain ticket."""

    action: Literal["high_alert", "normal", "score"]
    score: float | None = Field(default=None, ge=MIN_SCORE, le=MAX_SCORE)
    note: str | None = Field(default=None, max_length=MAX_NOTE)

    @model_validator(mode="after")
    def _score_only_for_score(self) -> Self:
        if (self.action == "score") != (self.score is not None):
            raise ValueError("score is required for, and only for, action=score")
        return self


class ResolveOut(BaseModel):
    correction: CorrectionOut
    notify_queued: bool


class RescoreOut(BaseModel):
    queued: bool
    event_id: str


class UncertainStats(BaseModel):
    count: int
    avg_wait_hours: float | None


class CountBy(BaseModel):
    key: str
    count: int


class CorrectionSummary(BaseModel):
    total: int
    raised: int
    lowered: int
    confirmed: int
    by_category: list[CountBy]
    by_user: list[CountBy]


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor: str
    action: str
    target: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    created_at: datetime


# ---------------------------------------------------------------- helpers


def _decision_or_404(session: Session, decision_id: int, *, lock: bool = False) -> Decision:
    decision = session.get(Decision, decision_id, with_for_update=lock or None)
    if decision is None:
        raise HTTPException(404, "Unknown decision")
    return decision


def _uncertain_stmt() -> Select[Any]:
    """Latest decision per ticket that is uncertain and has no correction yet."""
    newer = aliased(Decision)
    return select(Decision).where(
        Decision.uncertain.is_(True),
        ~exists().where(newer.ticket_id == Decision.ticket_id, newer.id > Decision.id),
        ~exists().where(Correction.decision_id == Decision.id),
    )


def _between(stmt: Any, column: Any, start: datetime | None, end: datetime | None) -> Any:
    """Both ends included, like every date range in the API."""
    if start is not None:
        stmt = stmt.where(column >= start)
    if end is not None:
        stmt = stmt.where(column <= end)
    return stmt


def _record_labels(session: Session, user: User, decision: Decision, body: CorrectionIn) -> None:
    if body.category is None and body.business_impact is None:
        return
    session.add(
        AuditLog(
            actor=user.slack_user_id[:128],
            action="corrections.labels",
            target=str(decision.id),
            before={"category": decision.category, "business_impact": decision.business_impact},
            after={
                "category": body.category.value if body.category else decision.category,
                "business_impact": (
                    body.business_impact.value if body.business_impact else decision.business_impact
                ),
            },
        )
    )


def _run(session: Session, fn: Any, **kwargs: Any) -> Correction:
    try:
        correction: Correction = fn(session, **kwargs)
    except EffortLensError as exc:
        raise HTTPException(422, str(exc)) from exc
    return correction


# ---------------------------------------------------------------- uncertain queue


@router.get("/uncertain")
def list_uncertain(
    user: LeadUser,
    session: SessionDep,
    cursor: str | None = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[DecisionSummary]:
    """Waiting for a human, oldest first."""
    stmt = _uncertain_stmt()
    if cursor is not None:
        at, last = decode_cursor(cursor)
        stmt = stmt.where(
            or_(Decision.created_at > at, and_(Decision.created_at == at, Decision.id > last))
        )
    stmt = stmt.order_by(Decision.created_at, Decision.id).limit(limit + 1)
    rows = list(session.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor(rows[-1].created_at, rows[-1].id)
    return Page[DecisionSummary](
        items=[DecisionSummary.model_validate(r) for r in rows], next_cursor=next_cursor
    )


@router.get("/uncertain/stats")
def uncertain_stats(user: LeadUser, session: SessionDep) -> UncertainStats:
    sub = _uncertain_stmt().subquery()
    count, avg_seconds = session.execute(
        select(
            func.count(),
            func.avg(func.extract("epoch", func.now() - sub.c.created_at)),
        ).select_from(sub)
    ).one()
    return UncertainStats(
        count=count, avg_wait_hours=None if avg_seconds is None else float(avg_seconds) / 3600
    )


@router.post("/decisions/{decision_id}/resolve")
def resolve_uncertain(
    decision_id: int,
    body: ResolveIn,
    user: LeadUser,
    session: SessionDep,
    source: Annotated[TicketSource | None, Depends(get_source)],
    base: Annotated[AppConfig, Depends(get_config)],
) -> ResolveOut:
    """Settle an uncertain ticket as a correction.

    high_alert: the score becomes at least the alert threshold, and an alert
    job is queued (it sends only in live mode). normal: the score ends up
    below the threshold. score: the given score.
    """
    # Locked, so two leads resolving the same ticket at once take turns.
    decision = _decision_or_404(session, decision_id, lock=True)
    if session.scalar(_uncertain_stmt().where(Decision.id == decision_id)) is None:
        raise HTTPException(409, "Decision is not waiting in the uncertain queue")
    if decision.ces is None:
        raise HTTPException(422, "Decision has no score to correct")

    threshold = effective_config(session, base).escalation.threshold
    if body.action == "score":
        assert body.score is not None
        target = body.score
    elif body.action == "high_alert":
        target = min(max(decision.ces, threshold), MAX_SCORE)
    else:
        target = max(min(decision.ces, threshold - NORMAL_MARGIN), MIN_SCORE)

    if target == decision.ces and body.action != "score":
        correction = _run(
            session,
            confirm_score,
            decision_id=decision_id,
            corrected_by=corrected_by_label(user.name, user.slack_user_id),
            origin="web",
            note=body.note,
        )
    else:
        correction = _run(
            session,
            apply_correction,
            source=source,
            decision_id=decision_id,
            new_score=target,
            corrected_by=corrected_by_label(user.name, user.slack_user_id),
            origin="web",
            note=body.note,
        )

    queued = False
    if body.action == "high_alert":
        queued = enqueue(
            session,
            decision.ticket_id,
            f"notify-{decision_id}",
            kind=JobKind.NOTIFY,
            payload={"decision_id": decision_id, "requested_by": user.slack_user_id},
        )
    return ResolveOut(correction=CorrectionOut.model_validate(correction), notify_queued=queued)


# ---------------------------------------------------------------- corrections


@router.post("/decisions/{decision_id}", status_code=201)
def correct_decision(
    decision_id: int,
    body: CorrectionIn,
    user: LeadUser,
    session: SessionDep,
    source: Annotated[TicketSource | None, Depends(get_source)],
) -> CorrectionOut:
    """The same record the Slack buttons make, with origin "web"."""
    decision = _decision_or_404(session, decision_id)
    if body.confirm:
        correction = _run(
            session,
            confirm_score,
            decision_id=decision_id,
            corrected_by=corrected_by_label(user.name, user.slack_user_id),
            origin="web",
            note=body.note,
        )
    else:
        assert body.score is not None
        correction = _run(
            session,
            apply_correction,
            source=source,
            decision_id=decision_id,
            new_score=body.score,
            corrected_by=corrected_by_label(user.name, user.slack_user_id),
            origin="web",
            note=body.note,
        )
    _record_labels(session, user, decision, body)
    return CorrectionOut.model_validate(correction)


@router.post("/tickets/{ticket_id}/rescore", status_code=202)
def rescore_ticket(ticket_id: str, user: LeadUser, session: SessionDep) -> RescoreOut:
    known = session.scalar(select(exists().where(Decision.ticket_id == ticket_id)))
    if not known:
        raise HTTPException(404, "Unknown ticket")
    _rescore_limiter.check(user.id)
    event_id = f"rescore-{uuid.uuid4().hex}"
    queued = enqueue(session, ticket_id, event_id)
    session.add(
        AuditLog(
            actor=user.slack_user_id[:128],
            action="decisions.rescore",
            target=ticket_id,
            after={"event_id": event_id, "queued": queued},
        )
    )
    return RescoreOut(queued=queued, event_id=event_id)


def _correction_filters(
    stmt: Any,
    ticket_id: str | None,
    origin: str | None,
    corrected_by: str | None,
    start: datetime | None,
    end: datetime | None,
) -> Any:
    if ticket_id:
        stmt = stmt.where(Correction.ticket_id == ticket_id)
    if origin:
        stmt = stmt.where(Correction.origin == origin)
    if corrected_by:
        # A Slack id also finds its "name (Uxxx)" rows (see corrected_by_label).
        stmt = stmt.where(
            or_(
                Correction.corrected_by == corrected_by,
                Correction.corrected_by.endswith(f" ({corrected_by})", autoescape=True),
            )
        )
    return _between(stmt, Correction.created_at, start, end)


@router.get("")
def list_corrections(
    user: LeadUser,
    session: SessionDep,
    ticket_id: str | None = None,
    origin: str | None = None,
    corrected_by: str | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    cursor: str | None = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[CorrectionOut]:
    stmt = _correction_filters(select(Correction), ticket_id, origin, corrected_by, from_, to)
    stmt = paginate(stmt, Correction.created_at, Correction.id, cursor, limit)
    rows, next_cursor = page_of(list(session.scalars(stmt)), limit, lambda r: (r.created_at, r.id))
    return Page[CorrectionOut](
        items=[CorrectionOut.model_validate(r) for r in rows], next_cursor=next_cursor
    )


@router.get("/summary")
def corrections_summary(
    user: LeadUser,
    session: SessionDep,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
) -> CorrectionSummary:
    """Direction of the corrections, the most corrected categories and the most active people."""
    base = _correction_filters(
        select(
            func.count(),
            func.count(case((Correction.new_score > Correction.old_score, 1))),
            func.count(case((Correction.new_score < Correction.old_score, 1))),
            func.count(case((Correction.new_score == Correction.old_score, 1))),
        ),
        None,
        None,
        None,
        from_,
        to,
    )
    total, raised, lowered, confirmed = session.execute(base).one()

    cat = func.coalesce(Decision.category, "unknown")
    cat_stmt = _between(
        select(cat, func.count())
        .select_from(Correction)
        .join(Decision, Decision.id == Correction.decision_id),
        Correction.created_at,
        from_,
        to,
    )
    cat_rows = session.execute(
        cat_stmt.group_by(cat).order_by(func.count().desc(), cat).limit(TOP_N)
    ).all()
    user_stmt = _between(
        select(Correction.corrected_by, func.count()), Correction.created_at, from_, to
    )
    user_rows = session.execute(
        user_stmt.group_by(Correction.corrected_by)
        .order_by(func.count().desc(), Correction.corrected_by)
        .limit(TOP_N)
    ).all()
    return CorrectionSummary(
        total=total,
        raised=raised,
        lowered=lowered,
        confirmed=confirmed,
        by_category=[CountBy(key=k, count=c) for k, c in cat_rows],
        by_user=[CountBy(key=k, count=c) for k, c in user_rows],
    )


# ---------------------------------------------------------------- audit log


@router.get("/audit")
def list_audit(
    user: AdminUser,
    session: SessionDep,
    action: str | None = None,
    actor: str | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    cursor: str | None = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> Page[AuditOut]:
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if actor:
        stmt = stmt.where(AuditLog.actor == actor)
    stmt = _between(stmt, AuditLog.created_at, from_, to)
    stmt = paginate(stmt, AuditLog.created_at, AuditLog.id, cursor, limit)
    rows, next_cursor = page_of(list(session.scalars(stmt)), limit, lambda r: (r.created_at, r.id))
    return Page[AuditOut](items=[AuditOut.model_validate(r) for r in rows], next_cursor=next_cursor)
