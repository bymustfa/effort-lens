"""Gold labels for evaluation: the next ticket to label, saving a label, agreement.

The ticket text is fetched from the source on every request, masked with
`core.pii.mask_history` and never stored. The model's score is never sent
here: it would steer the person labelling.
"""

from __future__ import annotations

from datetime import datetime
from itertools import combinations
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_config, get_session, get_source
from effortlens.config import AppConfig
from effortlens.core.errors import SourceUnavailable, TicketNotFound
from effortlens.core.models import BusinessImpact, Category
from effortlens.core.pii import mask_history
from effortlens.core.ports import TicketSource
from effortlens.db.models import Correction, Decision, DecisionStatus, GoldLabel, Role, User
from effortlens.settings_store import effective_config

router = APIRouter(prefix="/labeling", tags=["labeling"])

# How many labelled tickets the gold set is aiming for.
LABEL_TARGET = 200
# A decision below this CES counts as "low" effort when compared with a label;
# at or above the escalation threshold it counts as "high".
LOW_BELOW = 3.0
# Candidates tried per request before giving up (a ticket may be gone from the source).
CANDIDATES = 10

Effort = Literal["low", "medium", "high"]
Sample = Literal["auto", "random", "uncertain", "borderline", "corrected"]


class MaskedComment(BaseModel):
    id: str
    author_role: str
    body: str
    created_at: datetime
    public: bool
    channel: str | None


class MaskedTicket(BaseModel):
    ticket_id: str
    subject: str
    status: str
    created_at: datetime
    comments: list[MaskedComment]


class NextTicket(BaseModel):
    """The next ticket to label; `ticket` is None when nothing is left."""

    ticket: MaskedTicket | None
    decision_id: int | None
    remaining: int


class LabelIn(BaseModel):
    ticket_id: str = Field(min_length=1, max_length=64)
    effort: Effort
    score: float | None = Field(default=None, ge=1, le=7)
    category: Category | None = None
    business_impact: BusinessImpact | None = None
    decision_id: int | None = None


class LabelOut(BaseModel):
    id: int
    ticket_id: str
    labeler: str
    effort: str
    score: float | None
    category: str | None
    business_impact: str | None
    decision_id: int | None
    created_at: datetime


class Agreement(BaseModel):
    # Tickets labelled by at least two people, and how often the pairs agree on effort.
    shared_tickets: int
    labeler_agreement: float | None
    # Labels that could be compared with a scored decision, and how often effort matches.
    compared_with_model: int
    model_agreement: float | None


class Progress(BaseModel):
    labeled_by_me: int
    labeled_tickets: int
    target: int
    agreement: Agreement


def labeler_id(user: User) -> str:
    return user.slack_user_id


def effort_of(ces: float, threshold: float) -> Effort:
    """The effort band a decision falls into; the same banding for every comparison."""
    if ces >= threshold:
        return "high"
    return "low" if ces < LOW_BELOW else "medium"


def _candidates(
    sample: Sample, labeler: str, threshold: float, exclude: list[str]
) -> tuple[Select[Any], tuple[Any, ...]]:
    """The decisions this person may label next, and the order to offer them in."""
    latest = (
        select(func.max(Decision.id))
        .where(Decision.status == DecisionStatus.SCORED)
        .group_by(Decision.ticket_id)
        .scalar_subquery()
    )
    mine = (
        select(GoldLabel.id)
        .where(GoldLabel.ticket_id == Decision.ticket_id, GoldLabel.labeler == labeler)
        .exists()
    )
    stmt = select(Decision).where(Decision.id.in_(latest), ~mine)
    order: tuple[Any, ...]
    if exclude:
        stmt = stmt.where(Decision.ticket_id.not_in(exclude))
    match sample:
        case "uncertain":
            stmt = stmt.where(Decision.uncertain.is_(True))
            order = (Decision.id.desc(),)
        case "corrected":
            corrected = select(Correction.id).where(Correction.ticket_id == Decision.ticket_id)
            stmt = stmt.where(corrected.exists())
            order = (Decision.id.desc(),)
        case "borderline":
            stmt = stmt.where(Decision.ces.is_not(None))
            order = (func.abs(Decision.ces - threshold), Decision.id.desc())
        case "random":
            order = (func.random(),)
        case _:
            order = (Decision.uncertain.desc(), Decision.id.desc())
    return stmt, order


# Decision.ticket_id is String(64).
MAX_TICKET_ID = 64


@router.get("/next", response_model=NextTicket)
def next_ticket(
    session: Annotated[Session, Depends(get_session)],
    config: Annotated[AppConfig, Depends(get_config)],
    source: Annotated[TicketSource | None, Depends(get_source)],
    user: Annotated[User, Depends(require_role(Role.LEAD))],
    sample: Sample = "auto",
    exclude: Annotated[list[str], Query(max_length=500)] = [],  # noqa: B006
) -> NextTicket:
    """A ticket this person has not labelled, with its masked history and no score.

    `exclude` holds the ticket ids skipped in this sitting.
    """
    if any(len(tid) > MAX_TICKET_ID for tid in exclude):
        raise HTTPException(422, f"Ticket ids in exclude are at most {MAX_TICKET_ID} characters")
    if source is None:
        raise HTTPException(503, "No ticket source is configured")
    threshold = effective_config(session, config).escalation.threshold
    stmt, order = _candidates(sample, labeler_id(user), threshold, exclude)
    remaining = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(stmt.order_by(*order).limit(CANDIDATES))
    for decision in rows:
        try:
            history = mask_history(source.fetch_history(decision.ticket_id))
        except TicketNotFound:
            continue
        except SourceUnavailable as exc:
            raise HTTPException(502, "The ticket source is not reachable") from exc
        return NextTicket(
            ticket=MaskedTicket(
                ticket_id=history.ticket_id,
                subject=history.subject,
                status=history.status,
                created_at=history.created_at,
                comments=[
                    MaskedComment(
                        id=c.id,
                        author_role=c.author_role.value,
                        body=c.body,
                        created_at=c.created_at,
                        public=c.public,
                        channel=c.channel,
                    )
                    for c in history.comments
                ],
            ),
            decision_id=decision.id,
            remaining=remaining,
        )
    return NextTicket(ticket=None, decision_id=None, remaining=0)


@router.post("/labels", response_model=LabelOut)
def save_label(
    body: LabelIn,
    session: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(require_role(Role.LEAD))],
) -> GoldLabel:
    """Save this person's label for a ticket; a second save replaces the first."""
    if body.decision_id is not None:
        decision = session.get(Decision, body.decision_id)
        if decision is None or decision.ticket_id != body.ticket_id:
            raise HTTPException(422, "decision_id does not belong to this ticket")
    values = {
        "effort": body.effort,
        "score": body.score,
        "category": body.category.value if body.category else None,
        "business_impact": body.business_impact.value if body.business_impact else None,
        "decision_id": body.decision_id,
    }
    # One statement, so a double click or a retry replaces instead of failing.
    stmt = (
        insert(GoldLabel)
        .values(ticket_id=body.ticket_id, labeler=labeler_id(user), **values)
        .on_conflict_do_update(constraint="uq_gold_labels_ticket_labeler", set_=values)
        .returning(GoldLabel.id)
    )
    label_id = session.execute(stmt).scalar_one()
    label = session.get(GoldLabel, label_id, populate_existing=True)
    assert label is not None
    return label


@router.get("/progress", response_model=Progress)
def progress(
    session: Annotated[Session, Depends(get_session)],
    config: Annotated[AppConfig, Depends(get_config)],
    user: Annotated[User, Depends(require_role(Role.LEAD))],
) -> Progress:
    """How many tickets are labelled, and how well labelers and the model agree."""
    threshold = effective_config(session, config).escalation.threshold
    labels = list(session.scalars(select(GoldLabel)))
    me = labeler_id(user)

    by_ticket: dict[str, list[GoldLabel]] = {}
    for label in labels:
        by_ticket.setdefault(label.ticket_id, []).append(label)

    pairs = agree = shared = 0
    for group in by_ticket.values():
        if len(group) < 2:
            continue
        shared += 1
        for a, b in combinations(group, 2):
            pairs += 1
            agree += a.effort == b.effort

    latest = (
        select(Decision)
        .where(Decision.status == DecisionStatus.SCORED, Decision.ces.is_not(None))
        .where(Decision.ticket_id.in_(list(by_ticket)))
        .order_by(Decision.ticket_id, Decision.id.desc())
        .ext(distinct_on(Decision.ticket_id))
    )
    ces_by_ticket = {d.ticket_id: d.ces for d in session.scalars(latest) if d.ces is not None}
    compared = matched = 0
    for label in labels:
        ces = ces_by_ticket.get(label.ticket_id)
        if ces is None:
            continue
        compared += 1
        matched += label.effort == effort_of(ces, threshold)

    return Progress(
        labeled_by_me=sum(1 for label in labels if label.labeler == me),
        labeled_tickets=len(by_ticket),
        target=LABEL_TARGET,
        agreement=Agreement(
            shared_tickets=shared,
            labeler_agreement=agree / pairs if pairs else None,
            compared_with_model=compared,
            model_agreement=matched / compared if compared else None,
        ),
    )
