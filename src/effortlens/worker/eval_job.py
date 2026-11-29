"""Run a backtest queued from the web UI (job kind "eval").

payload: {"eval_run_id": int}. The handler marks the EvalRun running,
calls eval.backtest.run_backtest and stores the JSON report on the row.
"""

from __future__ import annotations

from datetime import datetime

from effortlens.core.errors import ConfigurationError
from effortlens.db.session import SessionFactory
from effortlens.worker.pipeline import Deps
from effortlens.worker.queue import ClaimedJob


def run_eval_job(
    session_factory: SessionFactory, deps: Deps, job: ClaimedJob, now: datetime
) -> str | None:
    raise ConfigurationError("Eval jobs are not implemented yet")
