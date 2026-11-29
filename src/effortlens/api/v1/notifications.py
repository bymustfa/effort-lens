"""History of the alerts that were actually sent."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_session
from effortlens.api.v1.pagination import DEFAULT_LIMIT, MAX_LIMIT, page_of, paginate
from effortlens.api.v1.schemas import Page
from effortlens.db.models import Notification, Role, User

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    """One sent alert. `decision_id` links to the decision it was about."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    decision_id: int
    ticket_id: str
    channel: str
    message_ref: str | None
    score: float
    reason: str
    created_at: datetime


@router.get("")
def list_notifications(
    user: Annotated[User, Depends(require_role(Role.VIEWER))],
    session: Annotated[Session, Depends(get_session)],
    channel: str | None = None,
    ticket_id: str | None = None,
    date_from: Annotated[datetime | None, Query(alias="from")] = None,
    date_to: Annotated[datetime | None, Query(alias="to")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> Page[NotificationOut]:
    stmt = select(Notification)
    if channel:
        stmt = stmt.where(Notification.channel == channel)
    if ticket_id:
        stmt = stmt.where(Notification.ticket_id == ticket_id)
    if date_from is not None:
        stmt = stmt.where(Notification.created_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(Notification.created_at <= date_to)
    rows = list(
        session.scalars(paginate(stmt, Notification.created_at, Notification.id, cursor, limit))
    )
    rows, next_cursor = page_of(rows, limit, lambda r: (r.created_at, r.id))
    return Page[NotificationOut](
        items=[NotificationOut.model_validate(r) for r in rows], next_cursor=next_cursor
    )
