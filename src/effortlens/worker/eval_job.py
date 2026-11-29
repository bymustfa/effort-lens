"""Run a backtest queued from the web UI (job kind "eval").

payload: {"eval_run_id": int}. The handler marks the EvalRun running,
calls eval.backtest.run_backtest and stores the JSON report on the row.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.config import AppConfig, LLMConfig, Secrets
from effortlens.core.errors import ConfigurationError, RetryableError, TicketNotFound
from effortlens.core.models import BusinessImpact, Category, TicketHistory
from effortlens.core.ports import LLMClient, TicketSource
from effortlens.db.models import EvalRun, EvalRunStatus, GoldLabel
from effortlens.db.session import SessionFactory, session_scope
from effortlens.eval.backtest import run_backtest
from effortlens.eval.dataset import DatasetError, Effort, load_dataset
from effortlens.eval.dataset import GoldLabel as DatasetLabel
from effortlens.eval.report import to_json
from effortlens.wiring import build_llm
from effortlens.worker.pipeline import Deps
from effortlens.worker.queue import ClaimedJob

logger = logging.getLogger(__name__)

DEMO = "demo"
GOLD = "gold"
MAX_ERROR_LENGTH = 500
# CES to use for a gold label that has no score of its own.
DEFAULT_GOLD_CES: dict[str, int] = {"low": 2, "medium": 4, "high": 6}


def gold_dataset_labels(rows: list[GoldLabel]) -> list[DatasetLabel]:
    """One dataset label per ticket from the stored gold labels.

    With several labelers the most common effort wins; a tie goes to the
    most recent label. Category and impact come from the newest label of the
    winning effort that has them.
    """
    by_ticket: dict[str, list[GoldLabel]] = {}
    for row in sorted(rows, key=lambda r: (r.created_at, r.id)):
        by_ticket.setdefault(row.ticket_id, []).append(row)
    labels: list[DatasetLabel] = []
    for ticket_id, group in sorted(by_ticket.items()):
        counts = Counter(r.effort for r in group)
        top = max(counts.values())
        winners = [r for r in group if counts[r.effort] == top]
        effort = winners[-1].effort
        agreeing = [r for r in group if r.effort == effort]
        newest = agreeing[-1]
        category = next((r.category for r in reversed(agreeing) if r.category), None)
        impact = next((r.business_impact for r in reversed(agreeing) if r.business_impact), None)
        ces = round(newest.score) if newest.score is not None else DEFAULT_GOLD_CES[effort]
        labels.append(
            DatasetLabel(
                ticket_id=ticket_id,
                effort=cast(Effort, effort),
                gold_ces=min(7, max(1, ces)),
                category=Category(category) if category else None,
                business_impact=BusinessImpact(impact) if impact else None,
                scenario="gold",
            )
        )
    return labels


def load_gold_dataset(
    session: Session, source: TicketSource, limit: int | None
) -> tuple[list[TicketHistory], list[DatasetLabel]]:
    """Tickets fetched from the source for the labelled ones; tickets that are gone are left out."""
    labels = gold_dataset_labels(list(session.scalars(select(GoldLabel))))
    tickets: list[TicketHistory] = []
    kept: list[DatasetLabel] = []
    for label in labels:
        if limit is not None and len(tickets) >= limit:
            break
        try:
            tickets.append(source.fetch_history(label.ticket_id))
        except TicketNotFound:
            logger.warning("gold ticket not found", extra={"ticket_id": label.ticket_id})
            continue
        kept.append(label)
    return tickets, kept


def _llm_for(
    provider: str, model: str | None, prompt_version: str | None, deps: Deps
) -> tuple[LLMClient, AppConfig]:
    """The client for the run's provider and model, and the config it runs under."""
    base = deps.config.llm
    wanted = LLMConfig.model_validate(
        {
            "provider": provider,
            "model": model or base.model,
            "prompt_version": prompt_version or base.prompt_version,
            "timeout_seconds": base.timeout_seconds,
        }
    )
    config = deps.config.model_copy(update={"llm": wanted})
    if wanted == base:
        return deps.llm, config
    return build_llm(config, Secrets()), config


def _fail(session_factory: SessionFactory, run_id: int, error: str, now: datetime) -> None:
    with session_scope(session_factory) as session:
        run = session.get(EvalRun, run_id)
        if run is not None:
            run.status = EvalRunStatus.FAILED
            run.error = error[:MAX_ERROR_LENGTH]
            run.finished_at = now


def run_eval_job(
    session_factory: SessionFactory, deps: Deps, job: ClaimedJob, now: datetime
) -> str | None:
    run_id = (job.payload or {}).get("eval_run_id")
    if not isinstance(run_id, int):
        raise ConfigurationError(f"Eval job {job.id} has no eval_run_id")

    with session_scope(session_factory) as session:
        run = session.get(EvalRun, run_id, with_for_update=True)
        if run is None:
            raise ConfigurationError(f"Eval run {run_id} does not exist")
        if run.status in (EvalRunStatus.DONE, EvalRunStatus.FAILED):
            return "skipped"
        run.status = EvalRunStatus.RUNNING
        run.started_at = now
        run.error = None
        dataset, runs, limit = run.dataset, run.runs, run.tickets
        provider, model, prompt_version = run.provider, run.model, run.prompt_version

    try:
        llm, config = _llm_for(provider, model, prompt_version, deps)
        with session_scope(session_factory) as session:
            if dataset == DEMO:
                tickets, labels = load_dataset()
                tickets, labels = tickets[:limit], labels[:limit]
            elif dataset == GOLD:
                tickets, labels = load_gold_dataset(session, deps.source, limit)
            else:
                raise ConfigurationError(f"Unknown eval dataset {dataset!r}")
        if not tickets:
            raise ConfigurationError("The dataset has no tickets")
        report = run_backtest(tickets, labels, llm, config, runs=runs)
    except RetryableError as exc:
        # The job will run again; show the run as waiting, not failed.
        with session_scope(session_factory) as session:
            waiting = session.get(EvalRun, run_id)
            if waiting is not None:
                waiting.status = EvalRunStatus.PENDING
                waiting.error = type(exc).__name__
        raise
    except (ConfigurationError, DatasetError, FileNotFoundError) as exc:
        # Safe to store in full: names settings and files, never ticket text.
        _fail(session_factory, run_id, f"{type(exc).__name__}: {exc}", now)
        raise
    except Exception as exc:
        _fail(session_factory, run_id, type(exc).__name__, now)
        raise

    with session_scope(session_factory) as session:
        done = session.get(EvalRun, run_id)
        if done is not None:
            done.status = EvalRunStatus.DONE
            done.report = json.loads(to_json(report))
            done.tickets = report.tickets
            done.cost_usd = report.total_cost_usd
            done.finished_at = now
    return EvalRunStatus.DONE
