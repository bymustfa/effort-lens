"""Overview numbers and the score distribution."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_config, get_session
from effortlens.api.v1.decisions import latest_per_ticket
from effortlens.api.v1.schemas import DecisionSummary
from effortlens.config import AppConfig
from effortlens.db.models import Correction, Decision, DecisionStatus, Notification, Role, User
from effortlens.settings_store import effective_config

router = APIRouter(prefix="/stats", tags=["stats"])

TOP_OPEN = 10
MAX_DISTRIBUTION_ROWS = 50_000


class CategoryImpactCount(BaseModel):
    category: str
    business_impact: str
    count: int


class TrendPoint(BaseModel):
    day: date
    scored: int
    high_effort: int
    avg_ces: float | None


class Overview(BaseModel):
    days: int
    since: datetime
    mode: str
    threshold: float
    scored: int
    unscored: int
    # Scored decisions at or above the effective alert threshold.
    high_effort: int
    uncertain: int
    alerts_sent: int
    cost_usd: float
    avg_latency_ms: float | None
    by_category: dict[str, int]
    by_impact: dict[str, int]
    category_by_impact: list[CategoryImpactCount]
    trend: list[TrendPoint]
    # Newest decision of each ticket at or above the threshold, highest first.
    top_open: list[DecisionSummary]
    # Share of alerted decisions that a person corrected; None without alerts.
    corrected_alert_share: float | None
    # Mean of (new score - old score) over corrections: positive means the system scores too low.
    avg_correction_delta: float | None
    corrections: int


class CorrectionPoint(BaseModel):
    ces: float
    new_score: float


class ScoreDistribution(BaseModel):
    """Raw scores, so the client can count `ces >= t` for any threshold t."""

    days: int
    threshold: float
    # Newest scored decision of each ticket in the window, ascending.
    ces: list[float]
    # Corrections made in the window, with the score the system had given.
    corrections: list[CorrectionPoint]


def _since(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


@router.get("/overview")
def overview(
    _: Annotated[User, Depends(require_role(Role.VIEWER))],
    session: Annotated[Session, Depends(get_session)],
    config: Annotated[AppConfig, Depends(get_config)],
    days: Annotated[int, Query(ge=1, le=365)] = 7,
) -> Overview:
    live = effective_config(session, config)
    threshold = live.escalation.threshold
    since = _since(days)
    in_window = Decision.created_at >= since
    scored = Decision.status == DecisionStatus.SCORED

    totals = session.execute(
        select(
            func.count().filter(scored),
            func.count().filter(Decision.status == DecisionStatus.UNSCORED),
            func.count().filter(scored, Decision.ces >= threshold),
            func.count().filter(scored, Decision.uncertain),
            func.coalesce(func.sum(Decision.cost_usd), 0.0),
            func.avg(Decision.latency_ms),
        ).where(in_window)
    ).one()

    pairs = session.execute(
        select(Decision.category, Decision.business_impact, func.count())
        .where(
            in_window, scored, Decision.category.is_not(None), Decision.business_impact.is_not(None)
        )
        .group_by(Decision.category, Decision.business_impact)
        .order_by(Decision.category, Decision.business_impact)
    ).all()
    by_category: dict[str, int] = {}
    by_impact: dict[str, int] = {}
    for category, impact, count in ((str(c), str(i), n) for c, i, n in pairs):
        by_category[category] = by_category.get(category, 0) + count
        by_impact[impact] = by_impact.get(impact, 0) + count

    day = func.date(Decision.created_at)
    per_day = {
        d: (n, high, avg)
        for d, n, high, avg in session.execute(
            select(
                day,
                func.count(),
                func.count().filter(Decision.ces >= threshold),
                func.avg(Decision.ces),
            )
            .where(in_window, scored)
            .group_by(day)
        )
    }
    today = datetime.now(UTC).date()
    trend = []
    for offset in range(days - 1, -1, -1):
        d = today - timedelta(days=offset)
        n, high, avg = per_day.get(d, (0, 0, None))
        trend.append(TrendPoint(day=d, scored=n, high_effort=high, avg_ces=avg))

    newest = latest_per_ticket()
    top = session.scalars(
        select(newest)
        .where(newest.created_at >= since, newest.ces >= threshold)
        .order_by(newest.ces.desc(), newest.id.desc())
        .limit(TOP_OPEN)
    )

    alerts_sent = (
        session.scalar(
            select(func.count()).select_from(Notification).where(Notification.created_at >= since)
        )
        or 0
    )
    alerted = select(Notification.decision_id).where(Notification.created_at >= since).distinct()
    alerted_total = session.scalar(select(func.count()).select_from(alerted.subquery())) or 0
    alerted_fixed = (
        session.scalar(
            select(func.count(func.distinct(Correction.decision_id))).where(
                Correction.decision_id.in_(alerted)
            )
        )
        or 0
    )
    correction_stats = session.execute(
        select(func.count(), func.avg(Correction.new_score - Correction.old_score)).where(
            Correction.created_at >= since
        )
    ).one()

    return Overview(
        days=days,
        since=since,
        mode=live.mode.value,
        threshold=threshold,
        scored=totals[0],
        unscored=totals[1],
        high_effort=totals[2],
        uncertain=totals[3],
        alerts_sent=alerts_sent,
        cost_usd=float(totals[4]),
        avg_latency_ms=None if totals[5] is None else float(totals[5]),
        by_category=by_category,
        by_impact=by_impact,
        category_by_impact=[
            CategoryImpactCount(category=str(c), business_impact=str(i), count=n)
            for c, i, n in pairs
        ],
        trend=trend,
        top_open=[DecisionSummary.model_validate(r) for r in top],
        corrected_alert_share=alerted_fixed / alerted_total if alerted_total else None,
        avg_correction_delta=None if correction_stats[1] is None else float(correction_stats[1]),
        corrections=correction_stats[0],
    )


@router.get("/score-distribution")
def score_distribution(
    _: Annotated[User, Depends(require_role(Role.VIEWER))],
    session: Annotated[Session, Depends(get_session)],
    config: Annotated[AppConfig, Depends(get_config)],
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> ScoreDistribution:
    live = effective_config(session, config)
    since = _since(days)
    newest = latest_per_ticket()
    scores = session.scalars(
        select(newest.ces)
        .where(newest.created_at >= since, newest.ces.is_not(None))
        .order_by(newest.ces)
        .limit(MAX_DISTRIBUTION_ROWS)
    )
    fixes = session.execute(
        select(Decision.ces, Correction.new_score)
        .join(Correction, Correction.decision_id == Decision.id)
        .where(Correction.created_at >= since, Decision.ces.is_not(None))
        .order_by(Correction.created_at.desc())
        .limit(MAX_DISTRIBUTION_ROWS)
    )
    return ScoreDistribution(
        days=days,
        threshold=live.escalation.threshold,
        ces=[float(s) for s in scores],
        corrections=[CorrectionPoint(ces=c, new_score=n) for c, n in fixes],
    )
