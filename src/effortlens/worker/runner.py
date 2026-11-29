"""The worker loop: claim a job, score the ticket, settle the job."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta

from effortlens.core.errors import ConfigurationError, RetryableError
from effortlens.db.models import Job, JobStatus
from effortlens.db.session import SessionFactory, session_scope
from effortlens.worker.pipeline import Deps, process_ticket
from effortlens.worker.queue import claim_next, complete, fail, requeue_stale

logger = logging.getLogger(__name__)

# Well above the slowest expected job (LLM timeout plus source and notifier calls).
STALE_TIMEOUT = timedelta(minutes=10)
REQUEUE_INTERVAL_SECONDS = 60.0


def run_once(session_factory: SessionFactory, deps: Deps, now: datetime | None = None) -> bool:
    """Process one job. Return False when no job was due.

    Three transactions: claim, process, settle. If the process dies between
    them the job stays running and `requeue_stale` brings it back.
    """

    def clock() -> datetime:
        return now or datetime.now(UTC)

    with session_scope(session_factory) as session:
        job = claim_next(session, clock())
        if job is None:
            return False
        job_id, ticket_id, attempt = job.id, job.ticket_id, job.attempts

    started = time.monotonic()
    error: str | None = None
    retryable = False
    decision_status: str | None = None
    try:
        with session_scope(session_factory) as session:
            decision = process_ticket(session, deps, ticket_id, job_id=job_id, now=clock())
            decision_status = decision.status
    except RetryableError as exc:
        # Class name only: exception messages may quote ticket content.
        error, retryable = type(exc).__name__, True
    except ConfigurationError as exc:
        # Safe to store in full, and the operator needs it to fix the setup.
        error = f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        error = type(exc).__name__

    with session_scope(session_factory) as session:
        current = session.get(Job, job_id, with_for_update=True)
        if current is None or current.status != JobStatus.RUNNING or current.attempts != attempt:
            # requeue_stale gave the job away while we worked; its new owner settles it.
            outcome = "abandoned"
        elif error is None:
            complete(session, current)
            outcome = JobStatus.DONE
        else:
            fail(session, current, error, retryable=retryable, now=clock())
            outcome = "retry" if current.status == JobStatus.PENDING else JobStatus.FAILED

    logger.info(
        json.dumps(
            {
                "event": "job",
                "job_id": job_id,
                "ticket_id": ticket_id,
                "attempt": attempt,
                "outcome": outcome,
                "decision": decision_status,
                "error": error,
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
        )
    )
    return True


def run_worker(
    session_factory: SessionFactory,
    deps: Deps,
    *,
    poll_interval: float = 1.0,
    stop: threading.Event | None = None,
    stale_timeout: timedelta = STALE_TIMEOUT,
    requeue_interval: float = REQUEUE_INTERVAL_SECONDS,
) -> None:
    """Run jobs until `stop` is set. Sleeps `poll_interval` seconds when idle."""
    stop = stop or threading.Event()
    last_requeue: float | None = None
    while not stop.is_set():
        worked = False
        try:
            if last_requeue is None or time.monotonic() - last_requeue >= requeue_interval:
                with session_scope(session_factory) as session:
                    recovered = requeue_stale(session, datetime.now(UTC), stale_timeout)
                last_requeue = time.monotonic()
                if recovered:
                    logger.warning(json.dumps({"event": "requeue_stale", "count": recovered}))
            worked = run_once(session_factory, deps)
        except Exception as exc:
            # Usually the database is unreachable. Keep going; no traceback, since
            # database errors can echo statement parameters.
            logger.error(json.dumps({"event": "worker_error", "error": type(exc).__name__}))
        if not worked:
            stop.wait(poll_interval)
