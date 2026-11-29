from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from effortlens.db.models import Job, JobStatus
from effortlens.worker.queue import backoff, claim_next, complete, enqueue, fail, requeue_stale

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("attempts", "seconds"),
    [(1, 30), (2, 60), (3, 120), (4, 240), (5, 480), (6, 900), (7, 900), (20, 900)],
)
def test_backoff(attempts: int, seconds: int) -> None:
    assert backoff(attempts) == timedelta(seconds=seconds)


db = pytest.mark.db


@db
def test_enqueue_is_idempotent(session: Any) -> None:
    assert enqueue(session, "1001", "evt-1") is True
    assert enqueue(session, "1001", "evt-1") is False
    assert enqueue(session, "1001", "evt-2") is True
    session.commit()
    assert len(session.scalars(select(Job)).all()) == 2


@db
def test_claim_takes_oldest_due_job_first(session: Any, add_job: Any) -> None:
    later = add_job(session, "2", "e", NOW - timedelta(minutes=1))
    oldest = add_job(session, "1", "e", NOW - timedelta(minutes=5))

    first = claim_next(session, NOW)
    assert first is not None
    assert first.id == oldest
    assert first.status == JobStatus.RUNNING
    assert first.attempts == 1
    assert first.locked_at == NOW
    second = claim_next(session, NOW)
    assert second is not None and second.id == later
    assert claim_next(session, NOW) is None


@db
def test_claim_respects_run_after(session: Any, add_job: Any) -> None:
    job_id = add_job(session, "1", "e", NOW + timedelta(seconds=10))
    assert claim_next(session, NOW) is None
    job = claim_next(session, NOW + timedelta(seconds=10))
    assert job is not None and job.id == job_id


@db
def test_concurrent_claims_never_share_a_job(session_factory: Any, add_job: Any) -> None:
    with session_factory() as setup:
        a = add_job(setup, "1", "e", NOW - timedelta(minutes=2))
        b = add_job(setup, "2", "e", NOW - timedelta(minutes=1))

    with session_factory() as s1, session_factory() as s2, session_factory() as s3:
        # Each claim holds its row lock until commit, so the next session skips it.
        j1 = claim_next(s1, NOW)
        j2 = claim_next(s2, NOW)
        j3 = claim_next(s3, NOW)
        assert j1 is not None and j2 is not None
        assert {j1.id, j2.id} == {a, b}
        assert j3 is None
        s1.commit()
        s2.commit()
        s3.commit()

    with session_factory() as check:
        jobs = check.scalars(select(Job)).all()
        assert all(j.status == JobStatus.RUNNING and j.attempts == 1 for j in jobs)


@db
def test_complete(session: Any, add_job: Any) -> None:
    add_job(session, "1", "e", NOW)
    job = claim_next(session, NOW)
    assert job is not None
    complete(session, job)
    session.commit()
    assert job.status == JobStatus.DONE
    assert job.locked_at is None


@db
def test_retryable_failure_backs_off_then_fails_after_max_attempts(
    session: Any, add_job: Any
) -> None:
    add_job(session, "1", "e", NOW)
    now = NOW
    for attempt in range(1, 5):
        job = claim_next(session, now)
        assert job is not None and job.attempts == attempt
        fail(session, job, "LLMUnavailable", retryable=True, now=now)
        session.commit()
        assert job.status == JobStatus.PENDING
        assert job.run_after == now + backoff(attempt)
        assert job.last_error == "LLMUnavailable"
        # Not due yet.
        assert claim_next(session, now + backoff(attempt) - timedelta(seconds=1)) is None
        now = job.run_after

    job = claim_next(session, now)
    assert job is not None and job.attempts == 5
    fail(session, job, "LLMUnavailable", retryable=True, now=now)
    session.commit()
    assert job.status == JobStatus.FAILED
    assert claim_next(session, now + timedelta(days=1)) is None


@db
def test_non_retryable_failure_fails_at_once(session: Any, add_job: Any) -> None:
    add_job(session, "1", "e", NOW)
    job = claim_next(session, NOW)
    assert job is not None
    fail(session, job, "x" * 1000, retryable=False, now=NOW)
    session.commit()
    assert job.status == JobStatus.FAILED
    assert job.last_error is not None and len(job.last_error) <= 200


@db
def test_requeue_stale(session: Any, add_job: Any) -> None:
    add_job(session, "1", "e", NOW)
    job = claim_next(session, NOW)
    assert job is not None
    session.commit()

    timeout = timedelta(minutes=10)
    assert requeue_stale(session, NOW + timedelta(minutes=5), timeout) == 0
    assert job.status == JobStatus.RUNNING

    later = NOW + timedelta(minutes=11)
    assert requeue_stale(session, later, timeout) == 1
    session.commit()
    assert job.status == JobStatus.PENDING
    assert job.attempts == 1
    assert job.locked_at is None
    again = claim_next(session, later)
    assert again is not None and again.id == job.id and again.attempts == 2


@db
def test_requeue_stale_fails_job_without_attempts_left(session: Any, add_job: Any) -> None:
    add_job(session, "1", "e", NOW)
    job = claim_next(session, NOW)
    assert job is not None
    job.attempts = job.max_attempts
    session.commit()
    assert requeue_stale(session, NOW + timedelta(hours=1), timedelta(minutes=10)) == 1
    session.commit()
    assert job.status == JobStatus.FAILED
