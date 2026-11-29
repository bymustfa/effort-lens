from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from effortlens.db.models import Job, JobStatus
from effortlens.db.session import SessionFactory


class _UnreachableSession:
    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise OperationalError("SELECT 1", {}, ConnectionRefusedError("connection refused"))

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_health_is_ok_without_database(make_app: Callable[..., FastAPI]) -> None:
    with TestClient(make_app()) as c:
        r = c.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_ready_is_503_when_database_is_unreachable(make_app: Callable[..., FastAPI]) -> None:
    app = make_app(session_factory=_UnreachableSession)
    with TestClient(app) as c:
        r = c.get("/health/ready")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable", "database": "unreachable"}
    assert "refused" not in r.text


@pytest.mark.db
def test_ready_reports_job_counts(
    make_app: Callable[..., FastAPI], session_factory: SessionFactory
) -> None:
    with session_factory.begin() as s:
        s.add_all(
            [
                Job(ticket_id="1", event_id="a"),
                Job(ticket_id="2", event_id="b"),
                Job(ticket_id="3", event_id="c", status=JobStatus.FAILED),
                Job(ticket_id="4", event_id="d", status=JobStatus.DONE),
            ]
        )
    with TestClient(make_app(session_factory=session_factory)) as c:
        r = c.get("/health/ready")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "database": "ok",
        "jobs": {"pending": 2, "running": 0, "failed": 1, "done": 1},
    }
