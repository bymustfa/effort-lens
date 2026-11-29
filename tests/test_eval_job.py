"""The eval job: runs a queued backtest and stores the report on the EvalRun."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from effortlens.config import AppConfig
from effortlens.core.errors import ConfigurationError, RetryableError, TicketNotFound
from effortlens.core.models import (
    Alert,
    AuthorRole,
    BusinessImpact,
    Category,
    Comment,
    LabelResult,
    LLMLabels,
    TicketHistory,
)
from effortlens.db.models import EvalRun, EvalRunStatus
from effortlens.db.models import GoldLabel as GoldRow
from effortlens.db.session import SessionFactory, session_scope
from effortlens.eval.dataset import GoldLabel
from effortlens.worker import eval_job
from effortlens.worker.eval_job import gold_dataset_labels, run_eval_job
from effortlens.worker.pipeline import Deps
from effortlens.worker.queue import ClaimedJob

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


class StubLLM:
    def __init__(self, model: str = "stub-model") -> None:
        self.model = model
        self.calls = 0

    def label(self, history: TicketHistory) -> LabelResult:
        self.calls += 1
        high = "down" in history.subject
        labels = LLMLabels(
            category=Category.HARDWARE if high else Category.BILLING,
            business_impact=BusinessImpact.BLOCKED if high else BusinessImpact.NONE,
            frustration=3 if high else 0,
            customer_repeating_info=high,
            confidence=0.9,
            reason="Stub.",
        )
        return LabelResult(
            labels=labels,
            model=self.model,
            prompt_version="v1",
            latency_ms=50,
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.002,
        )


class StubSource:
    def __init__(self, tickets: list[TicketHistory]) -> None:
        self.tickets = {t.ticket_id: t for t in tickets}

    def fetch_history(self, ticket_id: str) -> TicketHistory:
        try:
            return self.tickets[ticket_id]
        except KeyError:
            raise TicketNotFound(ticket_id) from None


class NullNotifier:
    def notify(self, alert: Alert) -> str | None:
        return None


def ticket(ticket_id: str, subject: str) -> TicketHistory:
    comments = [
        Comment(
            id=f"{ticket_id}-c{i}",
            author_role=AuthorRole.CUSTOMER,
            body=subject,
            created_at=T0 + timedelta(minutes=10 * i),
            channel="email",
        )
        for i in range(3)
    ]
    return TicketHistory(ticket_id=ticket_id, subject=subject, created_at=T0, comments=comments)


def label(ticket_id: str, effort: str, ces: int) -> GoldLabel:
    return GoldLabel.model_validate(
        {"ticket_id": ticket_id, "effort": effort, "gold_ces": ces, "category": "billing"}
    )


DEMO_TICKETS = [ticket("t-down", "terminal down"), ticket("t-invoice", "invoice copy")]
DEMO_LABELS = [label("t-down", "high", 7), label("t-invoice", "low", 1)]


@pytest.fixture
def llm() -> StubLLM:
    return StubLLM()


@pytest.fixture
def source() -> StubSource:
    return StubSource(DEMO_TICKETS)


@pytest.fixture
def deps(llm: StubLLM, source: StubSource) -> Deps:
    return Deps(source=source, llm=llm, notifier=NullNotifier(), config=AppConfig())


@pytest.fixture(autouse=True)
def small_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eval_job, "load_dataset", lambda: (DEMO_TICKETS, DEMO_LABELS))


def add_run(session_factory: SessionFactory, **fields: Any) -> int:
    values: dict[str, Any] = {
        "status": EvalRunStatus.PENDING,
        "dataset": "demo",
        "provider": "anthropic",
        "model": AppConfig().llm.model,
        "prompt_version": AppConfig().llm.prompt_version,
        "runs": 1,
    }
    values.update(fields)
    with session_scope(session_factory) as session:
        run = EvalRun(**values)
        session.add(run)
        session.flush()
        return run.id


def job_for(run_id: int | None) -> ClaimedJob:
    payload = None if run_id is None else {"eval_run_id": run_id}
    return ClaimedJob(1, "eval", None, payload, 1)


def get_run(session_factory: SessionFactory, run_id: int) -> EvalRun:
    with session_scope(session_factory) as session:
        run = session.get(EvalRun, run_id)
        assert run is not None
        session.expunge(run)
        return run


@pytest.mark.db
def test_demo_run_stores_the_report(
    session_factory: SessionFactory, deps: Deps, llm: StubLLM
) -> None:
    run_id = add_run(session_factory)
    assert run_eval_job(session_factory, deps, job_for(run_id), NOW) == EvalRunStatus.DONE
    run = get_run(session_factory, run_id)
    assert run.status == EvalRunStatus.DONE
    assert run.error is None
    assert run.started_at == NOW
    assert run.finished_at == NOW
    assert run.tickets == 2
    assert run.cost_usd == pytest.approx(0.004)
    assert run.report is not None
    assert run.report["tickets"] == 2
    assert run.report["high"]["f1"] == 1.0
    assert llm.calls == 2


@pytest.mark.db
def test_ticket_limit_applies_to_the_demo_set(
    session_factory: SessionFactory, deps: Deps, llm: StubLLM
) -> None:
    run_id = add_run(session_factory, tickets=1)
    run_eval_job(session_factory, deps, job_for(run_id), NOW)
    assert get_run(session_factory, run_id).tickets == 1
    assert llm.calls == 1


@pytest.mark.db
def test_other_provider_builds_its_own_llm(
    session_factory: SessionFactory,
    deps: Deps,
    llm: StubLLM,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[AppConfig] = []
    other = StubLLM("llama")

    def fake_build(config: AppConfig, secrets: object) -> StubLLM:
        built.append(config)
        return other

    monkeypatch.setattr(eval_job, "build_llm", fake_build)
    run_id = add_run(session_factory, provider="ollama", model="llama", prompt_version="v2", runs=1)
    run_eval_job(session_factory, deps, job_for(run_id), NOW)
    assert [(c.llm.provider, c.llm.model, c.llm.prompt_version) for c in built] == [
        ("ollama", "llama", "v2")
    ]
    assert other.calls == 2
    assert llm.calls == 0
    report = get_run(session_factory, run_id).report
    assert report is not None
    assert report["model"] == "llama"


@pytest.mark.db
def test_same_provider_reuses_the_worker_llm(
    session_factory: SessionFactory, deps: Deps, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: object) -> None:
        raise AssertionError("must not build a second client")

    monkeypatch.setattr(eval_job, "build_llm", boom)
    run_id = add_run(session_factory)
    run_eval_job(session_factory, deps, job_for(run_id), NOW)
    assert get_run(session_factory, run_id).status == EvalRunStatus.DONE


@pytest.mark.db
def test_gold_dataset_uses_stored_labels(session_factory: SessionFactory, deps: Deps) -> None:
    with session_scope(session_factory) as session:
        session.add_all(
            [
                GoldRow(ticket_id="t-down", labeler="UA", effort="high", score=6.4),
                GoldRow(ticket_id="t-invoice", labeler="UA", effort="low"),
                # Labelled but gone from the source: left out.
                GoldRow(ticket_id="t-gone", labeler="UA", effort="medium"),
            ]
        )
    run_id = add_run(session_factory, dataset="gold")
    run_eval_job(session_factory, deps, job_for(run_id), NOW)
    run = get_run(session_factory, run_id)
    assert run.status == EvalRunStatus.DONE
    assert run.tickets == 2
    assert run.report is not None
    assert {o["ticket_id"]: o["gold_ces"] for o in run.report["outcomes"]} == {
        "t-down": 6,
        "t-invoice": 2,
    }


@pytest.mark.db
def test_empty_gold_dataset_fails_with_a_message(
    session_factory: SessionFactory, deps: Deps
) -> None:
    run_id = add_run(session_factory, dataset="gold")
    with pytest.raises(ConfigurationError):
        run_eval_job(session_factory, deps, job_for(run_id), NOW)
    run = get_run(session_factory, run_id)
    assert run.status == EvalRunStatus.FAILED
    assert run.error is not None
    assert "no tickets" in run.error
    assert run.finished_at == NOW
    assert run.report is None


@pytest.mark.db
def test_unexpected_error_stores_only_the_class_name(
    session_factory: SessionFactory, deps: Deps, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("secret ticket text")

    monkeypatch.setattr(eval_job, "run_backtest", boom)
    run_id = add_run(session_factory)
    with pytest.raises(RuntimeError):
        run_eval_job(session_factory, deps, job_for(run_id), NOW)
    run = get_run(session_factory, run_id)
    assert run.status == EvalRunStatus.FAILED
    assert run.error == "RuntimeError"


@pytest.mark.db
def test_retryable_error_puts_the_run_back_to_pending(
    session_factory: SessionFactory, deps: Deps, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(*args: object, **kwargs: object) -> None:
        raise RetryableError("try later")

    monkeypatch.setattr(eval_job, "run_backtest", busy)
    run_id = add_run(session_factory)
    with pytest.raises(RetryableError):
        run_eval_job(session_factory, deps, job_for(run_id), NOW)
    run = get_run(session_factory, run_id)
    assert run.status == EvalRunStatus.PENDING
    assert run.error == "RetryableError"
    assert run.finished_at is None


@pytest.mark.db
def test_finished_runs_are_skipped(
    session_factory: SessionFactory, deps: Deps, llm: StubLLM
) -> None:
    done = add_run(session_factory, status=EvalRunStatus.DONE)
    failed = add_run(session_factory, status=EvalRunStatus.FAILED)
    assert run_eval_job(session_factory, deps, job_for(done), NOW) == "skipped"
    assert run_eval_job(session_factory, deps, job_for(failed), NOW) == "skipped"
    assert llm.calls == 0


@pytest.mark.db
def test_bad_payload_or_missing_run(session_factory: SessionFactory, deps: Deps) -> None:
    with pytest.raises(ConfigurationError):
        run_eval_job(session_factory, deps, job_for(None), NOW)
    with pytest.raises(ConfigurationError):
        run_eval_job(session_factory, deps, job_for(999), NOW)


def row(ticket_id: str, labeler: str, effort: str, hours: int, **fields: Any) -> GoldRow:
    return GoldRow(
        id=hours,
        ticket_id=ticket_id,
        labeler=labeler,
        effort=effort,
        created_at=T0 + timedelta(hours=hours),
        **fields,
    )


def test_gold_dataset_labels_majority_and_ties() -> None:
    rows = [
        row("a", "U1", "high", 1, score=6.0, category="billing"),
        row("a", "U2", "high", 2, score=7.0, business_impact="blocked"),
        row("a", "U3", "low", 3),
        # A tie goes to the most recent label.
        row("b", "U1", "low", 1),
        row("b", "U2", "medium", 2, score=3.6),
        # No score: the default for the effort; out-of-range scores are clamped.
        row("c", "U1", "high", 1),
        row("d", "U1", "low", 1, score=0.2),
    ]
    by_id = {label.ticket_id: label for label in gold_dataset_labels(rows)}
    assert by_id["a"].effort == "high"
    assert by_id["a"].gold_ces == 7
    assert by_id["a"].category == Category.BILLING
    assert by_id["a"].business_impact == BusinessImpact.BLOCKED
    assert by_id["b"].effort == "medium"
    assert by_id["b"].gold_ces == 4
    assert by_id["c"].gold_ces == 6
    assert by_id["d"].gold_ces == 1
