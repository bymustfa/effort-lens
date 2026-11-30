"""The job queue: list, retry, cancel."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from effortlens.api.auth import error_for, require_role
from effortlens.api.deps import get_session
from effortlens.api.v1.pagination import DEFAULT_LIMIT, MAX_LIMIT, page_of, paginate
from effortlens.api.v1.schemas import Page
from effortlens.db.models import AuditLog, Job, JobStatus, Role, User

router = APIRouter(prefix="/jobs", tags=["jobs"])

StatusFilter = Literal["pending", "running", "done", "failed", "cancelled"]
KindFilter = Literal["score", "eval", "notify"]
# Most ids an audit row lists; the count is always exact.
AUDIT_ID_LIMIT = 100


class JobOut(BaseModel):
    """One job as the queue page shows it. `last_error` never contains ticket text."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    ticket_id: str | None
    status: str
    attempts: int
    max_attempts: int
    run_after: datetime
    locked_at: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class JobCounts(BaseModel):
    pending: int = 0
    running: int = 0
    done: int = 0
    failed: int = 0
    cancelled: int = 0


class JobPage(Page[JobOut]):
    # Over the whole queue, not just the filtered page.
    counts: JobCounts
    # created_at of the oldest pending job: tells whether the queue is stuck.
    oldest_pending_at: datetime | None = None


class RetryAll(BaseModel):
    retried: int


@router.get("")
def list_jobs(
    user: Annotated[User, Depends(require_role(Role.VIEWER))],
    session: Annotated[Session, Depends(get_session)],
    status: StatusFilter | None = None,
    kind: KindFilter | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> JobPage:
    stmt = select(Job)
    if status is not None:
        stmt = stmt.where(Job.status == status)
    if kind is not None:
        stmt = stmt.where(Job.kind == kind)
    rows = list(session.scalars(paginate(stmt, Job.created_at, Job.id, cursor, limit)))
    rows, next_cursor = page_of(rows, limit, lambda r: (r.created_at, r.id))

    counts = JobCounts.model_validate(
        dict(session.execute(select(Job.status, func.count()).group_by(Job.status)).tuples().all())
    )
    oldest = session.scalar(select(func.min(Job.created_at)).where(Job.status == JobStatus.PENDING))
    return JobPage(
        items=[
            JobOut.model_validate(r).model_copy(
                update={"last_error": error_for(user, r.last_error)}
            )
            for r in rows
        ],
        next_cursor=next_cursor,
        counts=counts,
        oldest_pending_at=oldest,
    )


def _locked(session: Session, job_id: int) -> Job:
    job = session.scalars(select(Job).where(Job.id == job_id).with_for_update()).first()
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


def _requeue(job: Job) -> None:
    job.status = JobStatus.PENDING
    # The database clock, the one the worker checks due times against.
    job.run_after = func.now()
    job.attempts = 0
    job.locked_at = None


@router.post("/retry-failed")
def retry_failed(
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
    session: Annotated[Session, Depends(get_session)],
) -> RetryAll:
    """Put every failed job back on the queue."""
    ids = list(
        session.scalars(
            update(Job)
            .where(Job.status == JobStatus.FAILED)
            .values(status=JobStatus.PENDING, run_after=func.now(), attempts=0, locked_at=None)
            .returning(Job.id)
        )
    )
    if ids:
        session.add(
            AuditLog(
                actor=user.slack_user_id,
                action="jobs.retry_failed",
                target="jobs",
                before={"status": JobStatus.FAILED},
                after={
                    "status": JobStatus.PENDING,
                    "count": len(ids),
                    "job_ids": sorted(ids)[:AUDIT_ID_LIMIT],
                },
            )
        )
    return RetryAll(retried=len(ids))


@router.post("/{job_id}/retry")
def retry_job(
    job_id: int,
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
    session: Annotated[Session, Depends(get_session)],
) -> JobOut:
    """Reset a failed job to pending, due now."""
    job = _locked(session, job_id)
    if job.status != JobStatus.FAILED:
        raise HTTPException(409, f"Only failed jobs can be retried, this one is {job.status}")
    _requeue(job)
    session.add(
        AuditLog(
            actor=user.slack_user_id,
            action="jobs.retry",
            target=f"job:{job.id}",
            before={"status": JobStatus.FAILED},
            after={"status": JobStatus.PENDING, "kind": job.kind, "ticket_id": job.ticket_id},
        )
    )
    session.flush()
    session.refresh(job)
    return JobOut.model_validate(job)


@router.post("/{job_id}/cancel")
def cancel_job(
    job_id: int,
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
    session: Annotated[Session, Depends(get_session)],
) -> JobOut:
    """Stop a pending job before it runs. The queue never claims a cancelled job."""
    job = _locked(session, job_id)
    if job.status != JobStatus.PENDING:
        raise HTTPException(409, f"Only pending jobs can be cancelled, this one is {job.status}")
    job.status = JobStatus.CANCELLED
    session.add(
        AuditLog(
            actor=user.slack_user_id,
            action="jobs.cancel",
            target=f"job:{job.id}",
            before={"status": JobStatus.PENDING},
            after={"status": JobStatus.CANCELLED, "kind": job.kind, "ticket_id": job.ticket_id},
        )
    )
    session.flush()
    session.refresh(job)
    return JobOut.model_validate(job)
