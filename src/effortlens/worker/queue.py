"""Postgres job queue."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from effortlens.db.models import Job, JobKind, JobStatus

BACKOFF_BASE = timedelta(seconds=30)
BACKOFF_MAX = timedelta(minutes=15)
MAX_ERROR_LENGTH = 200
# A backtest over hundreds of tickets runs far longer than one score job.
EVAL_STALE_TIMEOUT = timedelta(hours=6)


@dataclass(frozen=True)
class ClaimedJob:
    """What a handler gets: a detached copy of the claimed row."""

    id: int
    kind: str
    ticket_id: str | None
    payload: dict[str, Any] | None
    attempt: int

    @classmethod
    def of(cls, job: Job) -> ClaimedJob:
        return cls(job.id, job.kind, job.ticket_id, job.payload, job.attempts)


def db_now(session: Session) -> datetime:
    """The database clock, which also stamps `run_after` on enqueue.

    The worker compares due times against this clock, never its own host
    clock: a host running a few milliseconds behind the database would
    otherwise see freshly queued jobs as not yet due.
    """
    return session.execute(select(func.now())).scalar_one()


def enqueue(
    session: Session,
    ticket_id: str | None,
    event_id: str,
    *,
    kind: str = JobKind.SCORE,
    payload: dict[str, Any] | None = None,
) -> bool:
    """Add a job. Return False if this (ticket_id, event_id) was already queued.

    Jobs without a ticket (eval) are never deduplicated, so give them a
    unique event_id. `payload` must not contain ticket text.
    """
    if ticket_id is None and kind != JobKind.EVAL:
        raise ValueError(f"A {kind} job needs a ticket_id")
    stmt = (
        insert(Job)
        .values(ticket_id=ticket_id, event_id=event_id, kind=kind, payload=payload)
        .on_conflict_do_nothing(constraint="uq_jobs_ticket_event")
        .returning(Job.id)
    )
    return session.execute(stmt).scalar_one_or_none() is not None


def backoff(attempts: int) -> timedelta:
    """Delay before the next try: 30s, 1m, 2m, 4m, ... capped at 15 minutes."""
    return min(BACKOFF_BASE * (1 << max(attempts - 1, 0)), BACKOFF_MAX)


def claim_next(session: Session, now: datetime) -> Job | None:
    """Take the oldest due pending job and mark it running.

    The row stays locked until the caller commits, and SKIP LOCKED makes
    concurrent workers pass over it instead of waiting or taking it twice.
    """
    stmt = (
        select(Job)
        .where(Job.status == JobStatus.PENDING, Job.run_after <= now)
        .order_by(Job.run_after, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = session.scalars(stmt).first()
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.locked_at = now
    session.flush()
    return job


def complete(session: Session, job: Job) -> None:
    job.status = JobStatus.DONE
    job.locked_at = None
    session.flush()


def fail(session: Session, job: Job, error: str, *, retryable: bool, now: datetime) -> None:
    """Retry later with backoff, or give up for good.

    `error` must be short and must not contain ticket text or secrets.
    """
    job.last_error = error[:MAX_ERROR_LENGTH]
    job.locked_at = None
    if retryable and job.attempts < job.max_attempts:
        job.status = JobStatus.PENDING
        job.run_after = now + backoff(job.attempts)
    else:
        job.status = JobStatus.FAILED
    session.flush()


def requeue_stale(session: Session, now: datetime, timeout: timedelta) -> int:
    """Recover jobs whose worker died. Return how many were recovered.

    The lost attempt still counts, so a job that keeps killing its worker
    ends up failed instead of looping forever.
    """
    stmt = (
        select(Job)
        .where(
            Job.status == JobStatus.RUNNING,
            or_(
                and_(Job.kind != JobKind.EVAL, Job.locked_at < now - timeout),
                and_(Job.kind == JobKind.EVAL, Job.locked_at < now - EVAL_STALE_TIMEOUT),
            ),
        )
        .with_for_update(skip_locked=True)
    )
    jobs = list(session.scalars(stmt))
    for job in jobs:
        job.locked_at = None
        job.last_error = "worker_timeout"
        if job.attempts < job.max_attempts:
            job.status = JobStatus.PENDING
            job.run_after = now
        else:
            job.status = JobStatus.FAILED
    session.flush()
    return len(jobs)
