"""Liveness and readiness probes."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from effortlens.api.deps import get_session_factory
from effortlens.db.models import Job, JobStatus
from effortlens.db.session import SessionFactory, session_scope

logger = logging.getLogger(__name__)

router = APIRouter()

JOB_STATUSES = (JobStatus.PENDING, JobStatus.RUNNING, JobStatus.FAILED, JobStatus.DONE)


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness: the process answers. Does not touch the database."""
    return {"status": "ok"}


@router.get("/health/ready", response_model=None)
def ready(
    factory: Annotated[SessionFactory, Depends(get_session_factory)],
) -> dict[str, Any] | JSONResponse:
    """Readiness: the database answers. Also reports job counts by status."""
    jobs = dict.fromkeys(JOB_STATUSES, 0)
    try:
        with session_scope(factory) as session:
            session.execute(text("SELECT 1"))
            rows = session.execute(select(Job.status, func.count()).group_by(Job.status))
            for status, count in rows:
                jobs[status] = count
    except SQLAlchemyError:
        logger.warning("readiness check failed", extra={"status": "db_unreachable"})
        return JSONResponse(
            status_code=503, content={"status": "unavailable", "database": "unreachable"}
        )
    return {"status": "ok", "database": "ok", "jobs": jobs}
