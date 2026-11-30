"""Evaluation runs: list, detail, compare, cost estimate and start.

A run is a backtest stored in `eval_runs`. Starting one only queues a job
(kind "eval"); the worker does the scoring and fills in the report.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, defer

from effortlens.api.auth import error_for, require_role
from effortlens.api.deps import get_config, get_secrets, get_session
from effortlens.api.v1.pagination import DEFAULT_LIMIT, MAX_LIMIT, page_of, paginate
from effortlens.api.v1.schemas import Page
from effortlens.config import AppConfig, Secrets
from effortlens.db.models import (
    AuditLog,
    Decision,
    EvalRun,
    EvalRunStatus,
    GoldLabel,
    JobKind,
    Role,
    User,
)
from effortlens.eval.backtest import BacktestReport
from effortlens.eval.dataset import DEFAULT_LABELS, load_labels
from effortlens.eval.report import TARGETS
from effortlens.worker.queue import enqueue

router = APIRouter(prefix="/eval", tags=["eval"])

Provider = Literal["anthropic", "openai", "ollama", "laya", "fake"]
Dataset = Literal["demo", "gold"]
PROVIDERS: tuple[str, ...] = ("anthropic", "openai", "ollama", "laya", "fake")
# Providers that need a key from the environment before a run can start.
KEY_NAMES = {"anthropic": "anthropic_api_key", "openai": "openai_api_key"}
# Recent decisions of a model that the cost estimate averages over.
COST_SAMPLE = 200
MAX_COMPARE = 6
MAX_DISAGREEMENTS = 100


class EvalRunSummary(BaseModel):
    id: int
    status: str
    dataset: str
    provider: str
    model: str | None
    prompt_version: str | None
    runs: int
    tickets: int | None
    cost_usd: float | None
    error: str | None
    started_by: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # Headline numbers of the report; None until the run is done.
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    mean_latency_ms: float | None = None


class TargetResult(BaseModel):
    name: str
    measured: float | None
    limit: float
    # True: the measured value must be at least `limit`; False: at most.
    at_least: bool
    percent: bool
    # None when nothing was measured.
    passed: bool | None


class EvalRunDetail(EvalRunSummary):
    report: BacktestReport | None
    targets: list[TargetResult]


class CompareRun(BaseModel):
    id: int
    dataset: str
    provider: str
    model: str | None
    prompt_version: str | None
    tickets: int
    scored: int
    precision: float | None
    recall: float | None
    f1: float | None
    category_accuracy: float | None
    spearman: float | None
    total_cost_usd: float | None
    mean_cost_usd: float | None
    mean_latency_ms: float | None


class TicketVerdict(BaseModel):
    run_id: int
    status: str
    ces: float | None
    predicted_high: bool
    # The run's call on "high" matched the gold label.
    correct: bool


class Disagreement(BaseModel):
    """A ticket one run got right and another got wrong."""

    ticket_id: str
    gold_effort: str
    verdicts: list[TicketVerdict]


class Comparison(BaseModel):
    runs: list[CompareRun]
    # Tickets present in every run, and how many of them the runs disagree on.
    shared_tickets: int
    disagreement_count: int
    disagreements: list[Disagreement]


class DatasetOption(BaseModel):
    id: str
    tickets: int


class EvalOptions(BaseModel):
    providers: list[str]
    default_provider: str
    default_model: str
    default_prompt_version: str
    datasets: list[DatasetOption]


class EvalRunIn(BaseModel):
    dataset: Dataset = "demo"
    provider: Provider | None = None
    model: str | None = Field(default=None, min_length=1, max_length=128)
    prompt_version: str | None = Field(default=None, min_length=1, max_length=32)
    runs: int = Field(default=1, ge=1, le=5)
    # Only the first N tickets.
    limit: int | None = Field(default=None, ge=1)
    # True: only estimate the cost; nothing is created.
    dry: bool = False


class CostEstimate(BaseModel):
    tickets: int
    runs: int
    calls: int
    # Average cost of one call of this model, from its recent decisions; None if unknown.
    unit_cost_usd: float | None
    total_usd: float | None
    # How many recent decisions the average is based on.
    sample_size: int


class EvalRunStarted(BaseModel):
    dry: bool
    estimate: CostEstimate
    run: EvalRunSummary | None


# ---------------------------------------------------------------- helpers


def _summary(
    viewer: User,
    run: EvalRun,
    precision: float | None = None,
    recall: float | None = None,
    f1: float | None = None,
    latency: float | None = None,
) -> EvalRunSummary:
    return EvalRunSummary(
        id=run.id,
        status=run.status,
        dataset=run.dataset,
        provider=run.provider,
        model=run.model,
        prompt_version=run.prompt_version,
        runs=run.runs,
        tickets=run.tickets,
        cost_usd=run.cost_usd,
        error=error_for(viewer, run.error),
        started_by=run.started_by,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        precision=precision,
        recall=recall,
        f1=f1,
        mean_latency_ms=latency,
    )


def _report_of(run: EvalRun) -> BacktestReport | None:
    if run.report is None:
        return None
    try:
        return BacktestReport.model_validate(run.report)
    except ValidationError:
        return None


def _targets(report: BacktestReport) -> list[TargetResult]:
    out: list[TargetResult] = []
    for t in TARGETS:
        value = t.value(report)
        passed = None if value is None else (value >= t.limit if t.at_least else value <= t.limit)
        out.append(
            TargetResult(
                name=t.name,
                measured=value,
                limit=t.limit,
                at_least=t.at_least,
                percent=t.percent,
                passed=passed,
            )
        )
    return out


def _dataset_size(session: Session, dataset: str) -> int:
    if dataset == "gold":
        return session.scalar(select(func.count(func.distinct(GoldLabel.ticket_id)))) or 0
    try:
        return len(load_labels(DEFAULT_LABELS))
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "The demo dataset is not available") from exc


def _unit_cost(session: Session, model: str) -> tuple[float | None, int]:
    recent = (
        select(Decision.cost_usd)
        .where(Decision.model == model, Decision.cost_usd.is_not(None))
        .order_by(Decision.id.desc())
        .limit(COST_SAMPLE)
        .subquery()
    )
    avg, count = session.execute(select(func.avg(recent.c.cost_usd), func.count())).one()
    return (float(avg) if avg is not None else None), int(count)


def _estimate(session: Session, body: EvalRunIn, model: str) -> CostEstimate:
    size = _dataset_size(session, body.dataset)
    tickets = min(size, body.limit) if body.limit is not None else size
    if tickets == 0:
        raise HTTPException(400, "The dataset has no tickets")
    unit, sample = _unit_cost(session, model)
    calls = tickets * body.runs
    return CostEstimate(
        tickets=tickets,
        runs=body.runs,
        calls=calls,
        unit_cost_usd=unit,
        total_usd=None if unit is None else unit * calls,
        sample_size=sample,
    )


def _get_run(session: Session, run_id: int) -> EvalRun:
    run = session.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(404, "Evaluation run not found")
    return run


# ---------------------------------------------------------------- routes


@router.get("/runs", response_model=Page[EvalRunSummary])
def list_runs(
    session: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(require_role(Role.VIEWER))],
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> Page[EvalRunSummary]:
    report = cast(Any, EvalRun.report)
    stmt: Select[Any] = select(
        EvalRun,
        report["high"]["precision"].as_float(),
        report["high"]["recall"].as_float(),
        report["high"]["f1"].as_float(),
        report["mean_latency_ms"].as_float(),
    ).options(defer(EvalRun.report))
    rows = list(session.execute(paginate(stmt, EvalRun.created_at, EvalRun.id, cursor, limit)))
    rows, next_cursor = page_of(rows, limit, lambda r: (r[0].created_at, r[0].id))
    return Page[EvalRunSummary](
        items=[_summary(user, *row) for row in rows],
        next_cursor=next_cursor,
    )


@router.get("/options", response_model=EvalOptions)
def options(
    session: Annotated[Session, Depends(get_session)],
    config: Annotated[AppConfig, Depends(get_config)],
    _user: Annotated[User, Depends(require_role(Role.ADMIN))],
) -> EvalOptions:
    datasets = []
    for name in ("demo", "gold"):
        try:
            datasets.append(DatasetOption(id=name, tickets=_dataset_size(session, name)))
        except HTTPException:
            datasets.append(DatasetOption(id=name, tickets=0))
    return EvalOptions(
        providers=list(PROVIDERS),
        default_provider=config.llm.provider,
        default_model=config.llm.model,
        default_prompt_version=config.llm.prompt_version,
        datasets=datasets,
    )


@router.get("/compare", response_model=Comparison)
def compare(
    session: Annotated[Session, Depends(get_session)],
    _user: Annotated[User, Depends(require_role(Role.VIEWER))],
    ids: Annotated[list[int], Query(min_length=2, max_length=MAX_COMPARE)],
) -> Comparison:
    """Two or more finished runs side by side, and the tickets they disagree on."""
    ids = list(dict.fromkeys(ids))
    if len(ids) < 2:
        raise HTTPException(422, "Pick at least two different runs")
    runs: list[EvalRun] = []
    reports: list[BacktestReport] = []
    for run_id in ids:
        run = _get_run(session, run_id)
        report = _report_of(run)
        if report is None:
            raise HTTPException(409, f"Run {run_id} has no report to compare")
        runs.append(run)
        reports.append(report)

    compare_runs = [
        CompareRun(
            id=run.id,
            dataset=run.dataset,
            provider=run.provider,
            model=run.model,
            prompt_version=run.prompt_version,
            tickets=report.tickets,
            scored=report.scored,
            precision=report.high.precision,
            recall=report.high.recall,
            f1=report.high.f1,
            category_accuracy=report.category_accuracy,
            spearman=report.spearman,
            total_cost_usd=report.total_cost_usd,
            mean_cost_usd=report.mean_cost_usd,
            mean_latency_ms=report.mean_latency_ms,
        )
        for run, report in zip(runs, reports, strict=True)
    ]

    outcomes = [{o.ticket_id: o for o in report.outcomes} for report in reports]
    shared = sorted(set.intersection(*(set(o) for o in outcomes)))
    disagreements: list[Disagreement] = []
    for ticket_id in shared:
        verdicts = []
        for run, by_id in zip(runs, outcomes, strict=True):
            o = by_id[ticket_id]
            verdicts.append(
                TicketVerdict(
                    run_id=run.id,
                    status=o.status,
                    ces=o.ces,
                    predicted_high=o.predicted_high,
                    correct=o.status == "scored" and o.predicted_high == (o.gold_effort == "high"),
                )
            )
        if len({v.correct for v in verdicts}) > 1:
            disagreements.append(
                Disagreement(
                    ticket_id=ticket_id,
                    gold_effort=outcomes[0][ticket_id].gold_effort,
                    verdicts=verdicts,
                )
            )
    return Comparison(
        runs=compare_runs,
        shared_tickets=len(shared),
        disagreement_count=len(disagreements),
        disagreements=disagreements[:MAX_DISAGREEMENTS],
    )


@router.get("/runs/{run_id}", response_model=EvalRunDetail)
def get_run(
    run_id: int,
    session: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(require_role(Role.VIEWER))],
) -> EvalRunDetail:
    run = _get_run(session, run_id)
    report = _report_of(run)
    base = _summary(
        user,
        run,
        report.high.precision if report else None,
        report.high.recall if report else None,
        report.high.f1 if report else None,
        report.mean_latency_ms if report else None,
    )
    return EvalRunDetail(
        **base.model_dump(),
        report=report,
        targets=_targets(report) if report else [],
    )


@router.post("/runs", response_model=EvalRunStarted)
def start_run(
    body: EvalRunIn,
    session: Annotated[Session, Depends(get_session)],
    config: Annotated[AppConfig, Depends(get_config)],
    secrets: Annotated[Secrets, Depends(get_secrets)],
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
) -> EvalRunStarted:
    """Estimate the cost (`dry`), or create a pending run and queue its job."""
    provider = body.provider or config.llm.provider
    model = body.model or config.llm.model
    prompt_version = body.prompt_version or config.llm.prompt_version
    estimate = _estimate(session, body, model)
    if body.dry:
        return EvalRunStarted(dry=True, estimate=estimate, run=None)

    key = KEY_NAMES.get(provider)
    if key is not None and not getattr(secrets, key):
        raise HTTPException(400, f"{key.upper()} is not set on the server")

    run = EvalRun(
        status=EvalRunStatus.PENDING,
        dataset=body.dataset,
        provider=provider,
        model=model,
        prompt_version=prompt_version,
        runs=body.runs,
        # The job reads this as its ticket limit.
        tickets=estimate.tickets,
        started_by=user.name,
    )
    session.add(run)
    session.flush()
    enqueue(
        session,
        None,
        f"eval-{run.id}",
        kind=JobKind.EVAL,
        payload={"eval_run_id": run.id},
    )
    session.add(
        AuditLog(
            actor=user.slack_user_id[:128],
            action="eval.start",
            target=f"eval_run:{run.id}",
            after={
                "dataset": body.dataset,
                "provider": provider,
                "model": model,
                "prompt_version": prompt_version,
                "runs": body.runs,
                "tickets": estimate.tickets,
                "estimated_usd": estimate.total_usd,
            },
        )
    )
    session.flush()
    session.refresh(run)
    return EvalRunStarted(dry=False, estimate=estimate, run=_summary(user, run))
