"""Ticket history, fetched live from the source and masked."""

from __future__ import annotations

import threading
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.api.auth import require_role
from effortlens.api.deps import get_session, get_source
from effortlens.api.v1.ratelimit import RateLimiter
from effortlens.core.errors import SourceUnavailable, TicketNotFound
from effortlens.core.models import TicketHistory
from effortlens.core.pii import mask_history
from effortlens.core.ports import TicketSource
from effortlens.db.models import AuditLog, Decision, Role, User

router = APIRouter(prefix="/tickets", tags=["tickets"])

CACHE_SECONDS = 60.0
CACHE_MAX_ENTRIES = 256
RATE_LIMIT = 60
RATE_WINDOW_SECONDS = 60.0

_limiter = RateLimiter(RATE_LIMIT, RATE_WINDOW_SECONDS, "ticket history requests")

# Masked copies only, in this process's memory: never in the database, never unmasked.
_cache: dict[str, tuple[float, TicketHistory]] = {}
_cache_lock = threading.Lock()


def _cached(ticket_id: str) -> TicketHistory | None:
    with _cache_lock:
        hit = _cache.get(ticket_id)
        if hit is None or hit[0] < time.monotonic():
            _cache.pop(ticket_id, None)
            return None
        return hit[1]


def _remember(ticket_id: str, history: TicketHistory) -> None:
    now = time.monotonic()
    with _cache_lock:
        if len(_cache) >= CACHE_MAX_ENTRIES:
            for key in [k for k, (expires, _) in _cache.items() if expires < now]:
                del _cache[key]
            if len(_cache) >= CACHE_MAX_ENTRIES:
                _cache.pop(next(iter(_cache)))
        _cache[ticket_id] = (now + CACHE_SECONDS, history)


@router.get("/{ticket_id}/history")
def ticket_history(
    ticket_id: str,
    response: Response,
    user: Annotated[User, Depends(require_role(Role.VIEWER))],
    session: Annotated[Session, Depends(get_session)],
    source: Annotated[TicketSource | None, Depends(get_source)],
    unmasked: Annotated[
        bool, Query(description="Admin and above; recorded in the audit log")
    ] = False,
) -> TicketHistory:
    if unmasked and Role.rank(user.role) < Role.rank(Role.ADMIN):
        # Committed now: the session rolls back when the 403 is raised.
        session.add(
            AuditLog(
                actor=user.slack_user_id, action="tickets.unmasked.refused", target=ticket_id[:128]
            )
        )
        session.commit()
        raise HTTPException(403, f"Needs role {Role.ADMIN}")
    # Ticket text must never be stored by a browser or proxy either.
    response.headers["Cache-Control"] = "no-store"

    # Only tickets EffortLens has scored: ids cannot be enumerated against the source.
    if session.scalar(select(Decision.id).where(Decision.ticket_id == ticket_id).limit(1)) is None:
        raise HTTPException(404, "Ticket not found")
    _limiter.check(user.id)

    if not unmasked and (hit := _cached(ticket_id)) is not None:
        return hit
    if source is None:
        raise HTTPException(503, "No ticket source is configured")
    try:
        history = source.fetch_history(ticket_id)
    except TicketNotFound:
        raise HTTPException(404, "Ticket not found") from None
    except SourceUnavailable:
        raise HTTPException(502, "The ticket source is unavailable") from None

    if unmasked:
        session.add(AuditLog(actor=user.slack_user_id, action="tickets.unmasked", target=ticket_id))
        return history
    masked = mask_history(history)
    _remember(ticket_id, masked)
    return masked
