"""Postgres job queue."""

from __future__ import annotations

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from effortlens.db.models import Job


def enqueue(session: Session, ticket_id: str, event_id: str) -> bool:
    """Add a job. Return False if this (ticket_id, event_id) was already queued."""
    stmt = (
        insert(Job)
        .values(ticket_id=ticket_id, event_id=event_id)
        .on_conflict_do_nothing(constraint="uq_jobs_ticket_event")
        .returning(Job.id)
    )
    return session.execute(stmt).scalar_one_or_none() is not None
