"""GET /jobs, retry, cancel: roles, filters, counts, paging and the audit trail."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from effortlens.api import auth
from effortlens.config import Secrets
from effortlens.db.models import AuditLog, Job, JobKind, JobStatus
from effortlens.db.session import SessionFactory, session_scope
from effortlens.worker.queue import claim_next

CSRF = {auth.CSRF_HEADER: "1"}
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


@pytest.fixture
def client(
    make_app: Callable[..., FastAPI],
    make_secrets: Callable[..., Secrets],
    session_factory: SessionFactory,
) -> TestClient:
    app = make_app(secrets=make_secrets(effortlens_dev_login=True), session_factory=session_factory)
    return TestClient(app)


def _sign_in(client: TestClient, role: str) -> None:
    resp = client.post("/api/v1/auth/dev-login", json={"role": role}, headers=CSRF)
    assert resp.status_code == 200


def _add(
    session_factory: SessionFactory,
    status: str,
    *,
    n: int = 1,
    kind: str = JobKind.SCORE,
    error: str | None = None,
    start: int = 0,
) -> list[int]:
    ids = []
    with session_scope(session_factory) as s:
        for i in range(n):
            job = Job(
                kind=kind,
                ticket_id=f"{1000 + start + i}" if kind != JobKind.EVAL else None,
                event_id=f"e{start + i}-{status}-{kind}",
                status=status,
                attempts=5 if status == JobStatus.FAILED else 0,
                last_error=error,
                created_at=T0 + timedelta(minutes=start + i),
            )
            s.add(job)
            s.flush()
            ids.append(job.id)
    return ids


def test_requires_sign_in(client: TestClient) -> None:
    assert client.get("/api/v1/jobs").status_code == 401


def test_list_counts_filters_and_oldest_pending(client: TestClient, session_factory) -> None:  # type: ignore[no-untyped-def]
    _add(session_factory, JobStatus.PENDING, n=2)
    _add(session_factory, JobStatus.DONE, n=3, start=10)
    _add(session_factory, JobStatus.FAILED, n=1, start=20, error="LLMUnavailable: timeout")
    _add(session_factory, JobStatus.PENDING, kind=JobKind.EVAL, start=30)
    _sign_in(client, "viewer")

    body = client.get("/api/v1/jobs").json()
    assert body["counts"] == {"pending": 3, "running": 0, "done": 3, "failed": 1, "cancelled": 0}
    assert len(body["items"]) == 7
    assert body["oldest_pending_at"].startswith("2026-11-02T09:00")

    failed = client.get("/api/v1/jobs", params={"status": "failed"}).json()
    # Error text can quote internal exceptions: admins only.
    assert [j["last_error"] for j in failed["items"]] == [None]
    assert failed["counts"]["done"] == 3  # counts ignore the filter
    _sign_in(client, "admin")
    failed = client.get("/api/v1/jobs", params={"status": "failed"}).json()
    assert [j["last_error"] for j in failed["items"]] == ["LLMUnavailable: timeout"]

    evals = client.get("/api/v1/jobs", params={"kind": "eval"}).json()
    assert [j["kind"] for j in evals["items"]] == ["eval"]
    assert "payload" not in evals["items"][0]

    assert client.get("/api/v1/jobs", params={"status": "bogus"}).status_code == 422


def test_keyset_paging_newest_first(client: TestClient, session_factory) -> None:  # type: ignore[no-untyped-def]
    _add(session_factory, JobStatus.DONE, n=5)
    _sign_in(client, "viewer")
    first = client.get("/api/v1/jobs", params={"limit": 2}).json()
    assert [j["ticket_id"] for j in first["items"]] == ["1004", "1003"]
    second = client.get("/api/v1/jobs", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert [j["ticket_id"] for j in second["items"]] == ["1002", "1001"]
    last = client.get("/api/v1/jobs", params={"limit": 2, "cursor": second["next_cursor"]}).json()
    assert [j["ticket_id"] for j in last["items"]] == ["1000"]
    assert last["next_cursor"] is None


def test_retry_resets_failed_job_and_audits(client: TestClient, session_factory) -> None:  # type: ignore[no-untyped-def]
    (job_id,) = _add(session_factory, JobStatus.FAILED, error="ConfigurationError: bad token")
    _sign_in(client, "admin")
    resp = client.post(f"/api/v1/jobs/{job_id}/retry", headers=CSRF)
    assert resp.status_code == 200
    assert resp.json()["status"] == "pending"
    with session_factory() as s:
        job = s.get(Job, job_id)
        assert job is not None
        assert (job.status, job.attempts) == (JobStatus.PENDING, 0)
        assert job.run_after <= datetime.now(UTC)
        # The queue picks it up again.
        assert claim_next(s, datetime.now(UTC)) is not None
        s.rollback()
        (audit,) = s.scalars(select(AuditLog).where(AuditLog.action == "jobs.retry"))
        assert audit.target == f"job:{job_id}"
        assert audit.before == {"status": "failed"}


def test_retry_only_failed(client: TestClient, session_factory) -> None:  # type: ignore[no-untyped-def]
    (job_id,) = _add(session_factory, JobStatus.DONE)
    _sign_in(client, "admin")
    assert client.post(f"/api/v1/jobs/{job_id}/retry", headers=CSRF).status_code == 409
    assert client.post("/api/v1/jobs/9999/retry", headers=CSRF).status_code == 404


def test_retry_failed_in_bulk(client: TestClient, session_factory) -> None:  # type: ignore[no-untyped-def]
    _add(session_factory, JobStatus.FAILED, n=3)
    _add(session_factory, JobStatus.DONE, n=2, start=10)
    _sign_in(client, "developer")
    assert client.post("/api/v1/jobs/retry-failed", headers=CSRF).json() == {"retried": 3}
    counts = client.get("/api/v1/jobs").json()["counts"]
    assert (counts["failed"], counts["pending"], counts["done"]) == (0, 3, 2)
    with session_factory() as s:
        (audit,) = s.scalars(select(AuditLog).where(AuditLog.action == "jobs.retry_failed"))
        assert audit.after is not None and audit.after["count"] == 3
    # Nothing left: no empty audit row.
    assert client.post("/api/v1/jobs/retry-failed", headers=CSRF).json() == {"retried": 0}
    with session_factory() as s:
        assert (
            len(list(s.scalars(select(AuditLog).where(AuditLog.action == "jobs.retry_failed"))))
            == 1
        )


def test_cancel_pending_job_and_queue_skips_it(client: TestClient, session_factory) -> None:  # type: ignore[no-untyped-def]
    (job_id,) = _add(session_factory, JobStatus.PENDING)
    _sign_in(client, "admin")
    resp = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=CSRF)
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    with session_factory() as s:
        assert claim_next(s, datetime.now(UTC) + timedelta(days=1)) is None
        (audit,) = s.scalars(select(AuditLog).where(AuditLog.action == "jobs.cancel"))
        assert audit.after is not None and audit.after["status"] == "cancelled"
    assert client.post(f"/api/v1/jobs/{job_id}/cancel", headers=CSRF).status_code == 409


@pytest.mark.parametrize("status", [JobStatus.RUNNING, JobStatus.DONE, JobStatus.FAILED])
def test_cancel_only_pending(client: TestClient, session_factory, status: str) -> None:  # type: ignore[no-untyped-def]
    (job_id,) = _add(session_factory, status)
    _sign_in(client, "admin")
    assert client.post(f"/api/v1/jobs/{job_id}/cancel", headers=CSRF).status_code == 409


@pytest.mark.parametrize("role", ["viewer", "lead"])
def test_actions_need_admin(client: TestClient, session_factory, role: str) -> None:  # type: ignore[no-untyped-def]
    (failed,) = _add(session_factory, JobStatus.FAILED)
    (pending,) = _add(session_factory, JobStatus.PENDING, start=5)
    _sign_in(client, role)
    assert client.get("/api/v1/jobs").status_code == 200
    assert client.post(f"/api/v1/jobs/{failed}/retry", headers=CSRF).status_code == 403
    assert client.post(f"/api/v1/jobs/{pending}/cancel", headers=CSRF).status_code == 403
    assert client.post("/api/v1/jobs/retry-failed", headers=CSRF).status_code == 403


def test_writes_need_csrf_header(client: TestClient, session_factory) -> None:  # type: ignore[no-untyped-def]
    (job_id,) = _add(session_factory, JobStatus.FAILED)
    _sign_in(client, "admin")
    assert client.post(f"/api/v1/jobs/{job_id}/retry").status_code == 403
