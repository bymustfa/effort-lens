from __future__ import annotations

import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from effortlens.adapters.llm.base import rejected
from effortlens.config import AppConfig, Escalation
from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable, NotifierUnavailable
from effortlens.core.models import Mode
from effortlens.db.models import Decision, DecisionStatus, Job, JobStatus, Notification
from effortlens.worker.runner import run_once, run_worker

pytestmark = pytest.mark.db

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)


def _job(session_factory: Any, job_id: int) -> Job:
    with session_factory() as s:
        job = s.get(Job, job_id)
        assert job is not None
        return job


def _decisions(session_factory: Any) -> list[Decision]:
    with session_factory() as s:
        return list(s.scalars(select(Decision).order_by(Decision.id)))


def test_empty_queue(session_factory: Any, make_deps: Any) -> None:
    assert run_once(session_factory, make_deps(), now=NOW) is False


def test_success_marks_job_done(
    session_factory: Any, make_deps: Any, make_history: Any, source: Any, add_job: Any
) -> None:
    source.add(make_history())
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", NOW)

    assert run_once(session_factory, make_deps(), now=NOW) is True

    job = _job(session_factory, job_id)
    assert job.status == JobStatus.DONE
    assert job.attempts == 1
    decisions = _decisions(session_factory)
    assert len(decisions) == 1
    assert decisions[0].job_id == job_id
    assert decisions[0].status == DecisionStatus.SCORED


def test_llm_down_job_not_lost(
    session_factory: Any, make_deps: Any, make_history: Any, source: Any, llm: Any, add_job: Any
) -> None:
    source.add(make_history())
    llm.errors = [LLMUnavailable("timeout")]
    deps = make_deps()
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", NOW)

    assert run_once(session_factory, deps, now=NOW) is True
    job = _job(session_factory, job_id)
    assert job.status == JobStatus.PENDING
    assert job.attempts == 1
    assert job.run_after == NOW + timedelta(seconds=30)
    assert job.last_error == "LLMUnavailable"
    assert _decisions(session_factory) == []

    # Not due yet.
    assert run_once(session_factory, deps, now=NOW + timedelta(seconds=29)) is False

    assert run_once(session_factory, deps, now=NOW + timedelta(seconds=30)) is True
    job = _job(session_factory, job_id)
    assert job.status == JobStatus.DONE
    assert job.attempts == 2
    assert [d.status for d in _decisions(session_factory)] == [DecisionStatus.SCORED]


def test_retryable_error_rolls_back_the_whole_attempt(
    session_factory: Any,
    make_deps: Any,
    make_history: Any,
    source: Any,
    notifier: Any,
    add_job: Any,
) -> None:
    source.add(make_history())
    notifier.errors = [NotifierUnavailable("503")]
    deps = make_deps(AppConfig(mode=Mode.LIVE, escalation=Escalation(threshold=1.5)))
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", NOW)

    run_once(session_factory, deps, now=NOW)

    assert _job(session_factory, job_id).status == JobStatus.PENDING
    assert _decisions(session_factory) == []
    with session_factory() as s:
        assert s.scalars(select(Notification)).all() == []


def test_invalid_output_completes_job_as_unscored(
    session_factory: Any, make_deps: Any, make_history: Any, source: Any, llm: Any, add_job: Any
) -> None:
    source.add(make_history())
    llm.errors = [LLMInvalidOutput("not JSON")]
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", NOW)

    run_once(session_factory, make_deps(), now=NOW)

    assert _job(session_factory, job_id).status == JobStatus.DONE
    assert [d.status for d in _decisions(session_factory)] == [DecisionStatus.UNSCORED]


@pytest.mark.parametrize("error", ["missing_ticket", "bug"])
def test_non_retryable_errors_fail_the_job(
    session_factory: Any,
    make_deps: Any,
    make_history: Any,
    source: Any,
    llm: Any,
    add_job: Any,
    error: str,
) -> None:
    if error == "bug":
        source.add(make_history())
        llm.errors = [RuntimeError("boom")]
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", NOW)

    assert run_once(session_factory, make_deps(), now=NOW) is True

    job = _job(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.last_error == ("TicketNotFound" if error == "missing_ticket" else "RuntimeError")
    assert _decisions(session_factory) == []


def test_configuration_errors_keep_their_message(
    session_factory: Any, make_deps: Any, make_history: Any, source: Any, llm: Any, add_job: Any
) -> None:
    source.add(make_history())
    llm.errors = [rejected("anthropic", 401)]
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", NOW)

    assert run_once(session_factory, make_deps(), now=NOW) is True

    job = _job(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.last_error == "LLMRequestRejected: anthropic: HTTP 401 (check the API key)"


def test_logs_one_line_per_job_without_ticket_text(
    session_factory: Any,
    make_deps: Any,
    make_history: Any,
    source: Any,
    add_job: Any,
    caplog: Any,
) -> None:
    source.add(make_history([("customer", "My secret body text")], subject="Secret subject"))
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", NOW)

    with caplog.at_level(logging.INFO, logger="effortlens.worker.runner"):
        run_once(session_factory, make_deps(), now=NOW)

    records = [r for r in caplog.records if r.name == "effortlens.worker.runner"]
    assert len(records) == 1
    line = json.loads(records[0].getMessage())
    assert line["job_id"] == job_id
    assert line["ticket_id"] == "1001"
    assert line["outcome"] == "done"
    assert isinstance(line["duration_ms"], int)
    assert "Secret" not in caplog.text
    assert "secret" not in caplog.text


def test_run_worker_processes_until_stopped(
    session_factory: Any, make_deps: Any, make_history: Any, source: Any, add_job: Any
) -> None:
    source.add(make_history())
    with session_factory() as s:
        job_id = add_job(s, "1001", "evt-1", datetime.now(UTC) - timedelta(minutes=1))

    stop = threading.Event()
    thread = threading.Thread(
        target=run_worker,
        args=(session_factory, make_deps()),
        kwargs={"poll_interval": 0.01, "stop": stop},
        daemon=True,
    )
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if _job(session_factory, job_id).status == JobStatus.DONE:
                break
            time.sleep(0.05)
    finally:
        stop.set()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert _job(session_factory, job_id).status == JobStatus.DONE


def test_runtime_settings_reach_the_worker(
    session_factory: Any, make_deps: Any, make_history: Any, source: Any, add_job: Any
) -> None:
    from effortlens.settings_store import SettingsCache, save_overrides

    source.add(make_history())
    base = AppConfig()
    with session_factory() as s:
        save_overrides(s, base, {"mode": "shadow"}, actor="U1")
        s.commit()
        add_job(s, "1001", "evt-1", NOW)

    assert run_once(session_factory, make_deps(base), now=NOW, settings=SettingsCache(base))

    assert _decisions(session_factory)[0].mode == Mode.SHADOW


def test_bad_runtime_settings_fail_the_job_with_message(
    session_factory: Any, make_deps: Any, add_job: Any
) -> None:
    from effortlens.db.models import Setting
    from effortlens.settings_store import SettingsCache

    base = AppConfig()
    with session_factory() as s:
        s.add(Setting(data={"llm": {"model": "x"}}, version=1))
        s.commit()
        job_id = add_job(s, "1001", "evt-1", NOW)

    run_once(session_factory, make_deps(base), now=NOW, settings=SettingsCache(base))

    job = _job(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.last_error is not None and "Not editable" in job.last_error


@pytest.mark.parametrize("kind", ["eval", "notify", "bogus"])
def test_unimplemented_kinds_fail_readably(session_factory: Any, make_deps: Any, kind: str) -> None:
    from effortlens.worker.queue import enqueue

    with session_factory() as s:
        ticket = None if kind == "eval" else "1001"
        assert enqueue(s, ticket, f"evt-{kind}", kind=kind)
        s.commit()

    assert run_once(session_factory, make_deps(), now=datetime.now(UTC) + timedelta(seconds=5))

    with session_factory() as s:
        job = s.scalars(select(Job)).one()
        assert job.status == JobStatus.FAILED
        assert job.last_error is not None and "ConfigurationError" in job.last_error


class _LaggingClock(datetime):
    """A host clock an hour behind the database."""

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return datetime.now(tz) - timedelta(hours=1)


def test_due_times_follow_the_database_clock(
    session_factory: Any,
    make_deps: Any,
    make_history: Any,
    source: Any,
    llm: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # enqueue stamps run_after with the database clock. A worker host whose
    # clock lags it must still see the job as due, and back off from it too.
    monkeypatch.setattr("effortlens.worker.runner.datetime", _LaggingClock)
    from effortlens.worker.queue import db_now, enqueue

    source.add(make_history())
    llm.errors = [LLMUnavailable("timeout")]
    with session_factory() as s:
        assert enqueue(s, "1001", "evt-1")
        s.commit()

    assert run_once(session_factory, make_deps()) is True
    with session_factory() as s:
        job = s.scalars(select(Job)).one()
        assert job.status == JobStatus.PENDING
        assert job.run_after - db_now(s) > timedelta(seconds=25)
