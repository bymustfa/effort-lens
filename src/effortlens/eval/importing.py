"""Turn a backtest report into a finished `eval_runs` row."""

from __future__ import annotations

from sqlalchemy.orm import Session

from effortlens.db.models import EvalRun, EvalRunStatus
from effortlens.eval.backtest import BacktestReport


def guess_provider(model: str) -> str:
    if model.startswith("claude"):
        return "anthropic"
    if model.startswith("laya"):
        return "laya"
    if model.startswith(("gpt", "o1", "o3", "o4")):
        return "openai"
    if model.startswith("fake"):
        return "fake"
    return "unknown"


def import_report(
    session: Session,
    report: BacktestReport,
    *,
    dataset: str,
    provider: str | None = None,
    started_by: str | None = None,
) -> EvalRun:
    """Add the run and flush. Does not commit."""
    run = EvalRun(
        status=EvalRunStatus.DONE,
        dataset=dataset[:128],
        provider=(provider or guess_provider(report.model))[:32],
        model=report.model[:128],
        prompt_version=report.prompt_version[:32],
        runs=report.runs,
        tickets=report.tickets,
        cost_usd=report.total_cost_usd,
        report=report.model_dump(mode="json"),
        started_by=started_by,
        started_at=report.generated_at,
        finished_at=report.generated_at,
    )
    session.add(run)
    session.flush()
    return run
