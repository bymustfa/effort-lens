"""Scoring decisions: list, detail, CSV export, rescore."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, exists, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, aliased

from effortlens.adapters.notifiers.blocks import breakdown_label
from effortlens.api.auth import error_for, require_role
from effortlens.api.deps import get_config, get_session, get_session_factory
from effortlens.api.v1.pagination import DEFAULT_LIMIT, MAX_LIMIT, page_of, paginate
from effortlens.api.v1.ratelimit import RateLimiter
from effortlens.api.v1.schemas import DecisionSummary, Page
from effortlens.config import AppConfig
from effortlens.core.models import LLMLabels, ScoreResult, Signals
from effortlens.db.models import AuditLog, Correction, Decision, Notification, Role, User
from effortlens.db.session import session_scope
from effortlens.settings_store import effective_config

router = APIRouter(prefix="/decisions", tags=["decisions"])

# A CSV export reads the whole filtered table: cap its size and how often it runs.
EXPORT_MAX_ROWS = 50_000
EXPORT_LIMIT = 5
_export_limiter = RateLimiter(EXPORT_LIMIT, 60, "CSV exports")

CSV_COLUMNS = (
    "id",
    "ticket_id",
    "created_at",
    "status",
    "mode",
    "ces",
    "uncertain",
    "category",
    "business_impact",
    "confidence",
    "model",
    "prompt_version",
    "cost_usd",
    "escalation_reason",
    "written_to_source",
)


# --------------------------------------------------------------- models


class BreakdownItem(BaseModel):
    """One scoring rule's contribution. `label` is the wording Slack alerts use."""

    key: str
    label: str
    points: float


class DecisionCorrection(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    old_score: float
    new_score: float
    corrected_by: str
    origin: str
    note: str | None
    created_at: datetime


class DecisionNotification(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    channel: str
    score: float
    reason: str
    created_at: datetime


class DecisionDetail(BaseModel):
    """Everything behind one score. Never includes ticket text."""

    decision: DecisionSummary
    latency_ms: int | None
    error: str | None
    # The effective alert threshold and mode now, to colour the score.
    threshold: float
    current_mode: str
    breakdown: list[BreakdownItem]
    # Sum of the points before the 7-point cap; None when the decision has no result.
    uncapped_score: float | None
    signals: Signals | None
    labels: LLMLabels | None
    other_decisions: list[DecisionSummary]
    corrections: list[DecisionCorrection]
    notifications: list[DecisionNotification]


# ---------------------------------------------------------------- query


def latest_per_ticket() -> Any:
    """`Decision`, restricted to the newest row of each ticket (DISTINCT ON)."""
    newest = (
        select(Decision)
        .ext(distinct_on(Decision.ticket_id))
        .order_by(Decision.ticket_id, Decision.created_at.desc(), Decision.id.desc())
        .subquery()
    )
    return aliased(Decision, newest)


class DecisionFilters(BaseModel):
    all: bool = False
    mode: str | None = None
    category: str | None = None
    impact: str | None = None
    uncertain: bool | None = None
    min_ces: float | None = None
    max_ces: float | None = None
    since: datetime | None = None
    until: datetime | None = None
    ticket_id: str | None = None
    alerted: bool | None = None
    corrected: bool | None = None
    model: str | None = None
    prompt_version: str | None = None


def filters_from_query(
    all: Annotated[
        bool, Query(description="Every decision, not just the newest per ticket")
    ] = False,
    mode: str | None = None,
    category: str | None = None,
    impact: str | None = None,
    uncertain: bool | None = None,
    min_ces: Annotated[float | None, Query(ge=1, le=7)] = None,
    max_ces: Annotated[float | None, Query(ge=1, le=7)] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    ticket_id: str | None = None,
    alerted: bool | None = None,
    corrected: bool | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> DecisionFilters:
    return DecisionFilters(
        all=all,
        mode=mode,
        category=category,
        impact=impact,
        uncertain=uncertain,
        min_ces=min_ces,
        max_ces=max_ces,
        since=since,
        until=until,
        ticket_id=ticket_id,
        alerted=alerted,
        corrected=corrected,
        model=model,
        prompt_version=prompt_version,
    )


def filtered_decisions(f: DecisionFilters) -> tuple[Select[Any], Any]:
    """A select over decisions with the filters applied, and the entity it selects."""
    d: Any = Decision if f.all else latest_per_ticket()
    stmt = select(d)
    if f.mode:
        stmt = stmt.where(d.mode == f.mode)
    if f.category:
        stmt = stmt.where(d.category == f.category)
    if f.impact:
        stmt = stmt.where(d.business_impact == f.impact)
    if f.uncertain is not None:
        stmt = stmt.where(d.uncertain == f.uncertain)
    if f.min_ces is not None:
        stmt = stmt.where(d.ces >= f.min_ces)
    if f.max_ces is not None:
        stmt = stmt.where(d.ces <= f.max_ces)
    if f.since is not None:
        stmt = stmt.where(d.created_at >= f.since)
    if f.until is not None:
        stmt = stmt.where(d.created_at <= f.until)
    if f.ticket_id:
        stmt = stmt.where(d.ticket_id == f.ticket_id)
    if f.model:
        stmt = stmt.where(d.model == f.model)
    if f.prompt_version:
        stmt = stmt.where(d.prompt_version == f.prompt_version)
    if f.alerted is not None:
        sent = exists().where(Notification.decision_id == d.id)
        stmt = stmt.where(sent if f.alerted else ~sent)
    if f.corrected is not None:
        fixed = exists().where(Correction.decision_id == d.id)
        stmt = stmt.where(fixed if f.corrected else ~fixed)
    return stmt, d


# --------------------------------------------------------------- routes


@router.get("")
def list_decisions(
    _: Annotated[User, Depends(require_role(Role.VIEWER))],
    session: Annotated[Session, Depends(get_session)],
    filters: Annotated[DecisionFilters, Depends(filters_from_query)],
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> Page[DecisionSummary]:
    stmt, d = filtered_decisions(filters)
    rows = list(session.scalars(paginate(stmt, d.created_at, d.id, cursor, limit)))
    rows, next_cursor = page_of(rows, limit, lambda r: (r.created_at, r.id))
    return Page[DecisionSummary](
        items=[DecisionSummary.model_validate(r) for r in rows], next_cursor=next_cursor
    )


def _csv_cell(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        # Keep spreadsheets from running a ticket id as a formula.
        return "'" + value
    return value


def _csv_line(values: list[Any]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow(values)
    return buffer.getvalue()


@router.get("/export.csv")
def export_csv(
    request: Request,
    user: Annotated[User, Depends(require_role(Role.VIEWER))],
    filters: Annotated[DecisionFilters, Depends(filters_from_query)],
) -> StreamingResponse:
    """The same rows as the list, streamed, newest first and at most
    `EXPORT_MAX_ROWS`. No ticket text and no model rationale."""
    _export_limiter.check(user.id)
    factory = get_session_factory(request)
    with session_scope(factory) as session:
        session.add(
            AuditLog(
                actor=user.slack_user_id[:128],
                action="decisions.export",
                target="decisions.csv",
                after=filters.model_dump(mode="json", exclude_none=True),
            )
        )

    def rows() -> Iterator[str]:
        yield _csv_line(list(CSV_COLUMNS))
        with session_scope(factory) as session:
            stmt, d = filtered_decisions(filters)
            stmt = stmt.order_by(d.created_at.desc(), d.id.desc()).limit(EXPORT_MAX_ROWS)
            for row in session.scalars(stmt.execution_options(yield_per=500)):
                yield _csv_line([_csv_cell(getattr(row, c)) for c in CSV_COLUMNS])

    return StreamingResponse(
        rows(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="decisions.csv"'},
    )


@router.get("/{decision_id}")
def get_decision(
    decision_id: int,
    user: Annotated[User, Depends(require_role(Role.VIEWER))],
    session: Annotated[Session, Depends(get_session)],
    config: Annotated[AppConfig, Depends(get_config)],
) -> DecisionDetail:
    row = session.get(Decision, decision_id)
    if row is None:
        raise HTTPException(404, "Decision not found")
    live = effective_config(session, config)

    breakdown: list[BreakdownItem] = []
    uncapped: float | None = None
    signals: Signals | None = None
    labels: LLMLabels | None = None
    if row.result is not None:
        result = ScoreResult.model_validate(row.result)
        signals, labels = result.signals, result.labels
        uncapped = sum(result.breakdown.values())
        breakdown = [
            BreakdownItem(key=key, label=breakdown_label(key, result), points=points)
            for key, points in result.breakdown.items()
        ]

    others = session.scalars(
        select(Decision)
        .where(Decision.ticket_id == row.ticket_id, Decision.id != row.id)
        .order_by(Decision.created_at.desc(), Decision.id.desc())
    )
    corrections = session.scalars(
        select(Correction)
        .where(Correction.decision_id == row.id)
        .order_by(Correction.created_at, Correction.id)
    )
    notifications = session.scalars(
        select(Notification)
        .where(Notification.decision_id == row.id)
        .order_by(Notification.created_at, Notification.id)
    )
    return DecisionDetail(
        decision=DecisionSummary.model_validate(row),
        latency_ms=row.latency_ms,
        error=error_for(user, row.error),
        threshold=live.escalation.threshold,
        current_mode=live.mode.value,
        breakdown=breakdown,
        uncapped_score=uncapped,
        signals=signals,
        labels=labels,
        other_decisions=[DecisionSummary.model_validate(o) for o in others],
        corrections=[DecisionCorrection.model_validate(c) for c in corrections],
        notifications=[DecisionNotification.model_validate(n) for n in notifications],
    )
