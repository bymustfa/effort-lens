"""Score a labelled dataset with a real (or fake) model and measure the result.

For each ticket, the same steps the worker runs:

1. mask PII (when `config.mask_pii`),
2. extract signals, with "now" at the last comment,
3. ask the model for labels,
4. compute the CES.

Model calls run in a thread pool. `LLMInvalidOutput` leaves a ticket
"unscored" and `LLMUnavailable` is retried a few times before the ticket is
counted as an "error". Neither is predicted high, which is what the alerting
would have done.

With `runs > 1` every ticket is labelled several times. The first scored run
is the one measured; the others only feed the consistency metric.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from effortlens.config import AppConfig
from effortlens.core.errors import EffortLensError, LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LabelResult,
    ScoreResult,
    Signals,
    TicketHistory,
)
from effortlens.core.pii import mask_history
from effortlens.core.ports import LLMClient
from effortlens.core.scoring import compute_score
from effortlens.core.signals import extract_signals
from effortlens.eval import metrics
from effortlens.eval.dataset import Effort, GoldLabel, validate_dataset

Status = Literal["scored", "unscored", "error"]
WORST_ERRORS = 20


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class TicketOutcome(_Model):
    ticket_id: str
    scenario: str
    language: str
    hard_case: bool
    gold_effort: Effort
    gold_ces: int
    gold_category: Category | None
    gold_impact: BusinessImpact | None
    status: Status
    # From the first scored run; None unless status is "scored".
    ces: float | None = None
    predicted_high: bool = False
    uncertain: bool | None = None
    category: Category | None = None
    business_impact: BusinessImpact | None = None
    confidence: float | None = None
    reason: str | None = None
    # CES of every scored run, in run order.
    ces_runs: list[float] = []
    error: str | None = None


class Breakdown(_Model):
    """Headline metrics for one slice of the dataset."""

    name: str
    tickets: int
    scored: int
    gold_high: int
    precision: float | None
    recall: float | None
    f1: float | None
    category_accuracy: float | None
    spearman: float | None
    uncertainty_rate: float | None
    mean_abs_error: float | None


class WorstError(_Model):
    ticket_id: str
    scenario: str
    language: str
    gold_effort: Effort
    gold_ces: int
    ces: float | None
    abs_error: float | None
    missed_high: bool
    status: Status
    gold_category: Category | None
    category: Category | None
    reason: str | None


class BacktestReport(_Model):
    generated_at: datetime
    model: str
    prompt_version: str
    threshold: float
    min_confidence: float
    mask_pii: bool
    runs: int

    tickets: int
    scored: int
    unscored: int
    errors: int

    high: metrics.BinaryMetrics
    threshold_sweep: list[metrics.BinaryMetrics]
    category_accuracy: float | None
    confusion_matrix: dict[Category, dict[Category, int]]
    spearman: float | None
    mean_abs_error: float | None
    consistency: metrics.Consistency
    uncertainty_rate: float | None

    by_language: list[Breakdown]
    by_hard_case: list[Breakdown]
    by_hard_scenario: list[Breakdown]

    calls: int
    total_cost_usd: float | None
    mean_cost_usd: float | None
    mean_latency_ms: float | None
    input_tokens: int
    output_tokens: int

    worst_errors: list[WorstError]
    outcomes: list[TicketOutcome]


@dataclass(frozen=True)
class _Prepared:
    history: TicketHistory
    signals: Signals


@dataclass(frozen=True)
class _Call:
    result: LabelResult | None
    status: Status
    error: str | None = None


def run_backtest(
    tickets: Sequence[TicketHistory],
    labels: Sequence[GoldLabel],
    llm: LLMClient,
    config: AppConfig,
    *,
    runs: int = 1,
    workers: int = 4,
    limit: int | None = None,
    retries: int = 2,
    retry_pause: float = 1.0,
) -> BacktestReport:
    """Label and score every ticket `runs` times and measure against the gold labels."""
    if runs < 1:
        raise ValueError("runs must be at least 1")
    validate_dataset(tickets, labels)
    gold_by_id = {g.ticket_id: g for g in labels}
    selected = list(tickets if limit is None else tickets[:limit])
    gold = [gold_by_id[t.ticket_id] for t in selected]
    prepared = [_prepare(t, config) for t in selected]

    def call(index: int) -> _Call:
        return _label_with_retry(llm, prepared[index].history, retries, retry_pause)

    jobs = [i for _ in range(runs) for i in range(len(prepared))]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(call, jobs))
    per_ticket: list[list[_Call]] = [[] for _ in prepared]
    for index, result in zip(jobs, results, strict=True):
        per_ticket[index].append(result)

    threshold = config.escalation.threshold
    outcomes = [
        _outcome(p, g, calls, config, threshold)
        for p, g, calls in zip(prepared, gold, per_ticket, strict=True)
    ]
    label_results = [c.result for c in results if c.result is not None]
    return _report(outcomes, label_results, config, runs)


def _prepare(ticket: TicketHistory, config: AppConfig) -> _Prepared:
    history = mask_history(ticket) if config.mask_pii else ticket
    now = history.comments[-1].created_at if history.comments else history.created_at
    return _Prepared(history=history, signals=extract_signals(history, now))


def _label_with_retry(
    llm: LLMClient,
    history: TicketHistory,
    retries: int,
    pause: float,
) -> _Call:
    attempt = 0
    while True:
        try:
            return _Call(result=llm.label(history), status="scored")
        except LLMInvalidOutput as exc:
            return _Call(result=None, status="unscored", error=str(exc))
        except LLMUnavailable as exc:
            if attempt >= retries:
                return _Call(result=None, status="error", error=str(exc))
            attempt += 1
            time.sleep(pause)
        except EffortLensError as exc:
            return _Call(result=None, status="error", error=f"{type(exc).__name__}: {exc}")


def _outcome(
    prepared: _Prepared,
    gold: GoldLabel,
    calls: list[_Call],
    config: AppConfig,
    threshold: float,
) -> TicketOutcome:
    base: dict[str, Any] = {
        "ticket_id": gold.ticket_id,
        "scenario": gold.scenario,
        "language": gold.language,
        "hard_case": gold.hard_case,
        "gold_effort": gold.effort,
        "gold_ces": gold.gold_ces,
        "gold_category": gold.category,
        "gold_impact": gold.business_impact,
    }
    scores: list[ScoreResult] = [
        compute_score(gold.ticket_id, prepared.signals, c.result, config)
        for c in calls
        if c.result is not None
    ]
    if not scores:
        status: Status = "unscored" if any(c.status == "unscored" for c in calls) else "error"
        error = next((c.error for c in calls if c.status == status), None)
        return TicketOutcome(**base, status=status, error=error)
    first = scores[0]
    return TicketOutcome(
        **base,
        status="scored",
        ces=first.ces,
        predicted_high=first.ces >= threshold,
        uncertain=first.uncertain,
        category=first.labels.category,
        business_impact=first.labels.business_impact,
        confidence=first.labels.confidence,
        reason=first.labels.reason,
        ces_runs=[s.ces for s in scores],
    )


def _report(
    outcomes: list[TicketOutcome],
    results: list[LabelResult],
    config: AppConfig,
    runs: int,
) -> BacktestReport:
    threshold = config.escalation.threshold
    predicted = [o.ces for o in outcomes]
    gold_high = [o.gold_effort == "high" for o in outcomes]
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    hard_scenarios = sorted({o.scenario for o in outcomes if o.hard_case})
    return BacktestReport(
        generated_at=datetime.now(UTC),
        # With no successful call the real model id is unknown; name the provider
        # so a run that failed entirely is not reported as the default model.
        model=results[0].model
        if results
        else f"{config.llm.provider}/{config.llm.model} (no successful calls)",
        prompt_version=results[0].prompt_version if results else config.llm.prompt_version,
        threshold=threshold,
        min_confidence=config.escalation.min_confidence,
        mask_pii=config.mask_pii,
        runs=runs,
        tickets=len(outcomes),
        scored=sum(o.status == "scored" for o in outcomes),
        unscored=sum(o.status == "unscored" for o in outcomes),
        errors=sum(o.status == "error" for o in outcomes),
        high=metrics.binary_metrics(predicted, gold_high, threshold),
        threshold_sweep=metrics.threshold_sweep(predicted, gold_high),
        category_accuracy=metrics.category_accuracy(
            [o.category for o in outcomes], [o.gold_category for o in outcomes]
        ),
        confusion_matrix=metrics.confusion_matrix(
            [o.category for o in outcomes], [o.gold_category for o in outcomes]
        ),
        spearman=metrics.spearman(predicted, [o.gold_ces for o in outcomes]),
        mean_abs_error=_mean_abs_error(outcomes),
        consistency=metrics.consistency([o.ces_runs for o in outcomes]),
        uncertainty_rate=_uncertainty(outcomes),
        by_language=[
            _breakdown(lang, [o for o in outcomes if o.language == lang], threshold)
            for lang in sorted({o.language for o in outcomes})
        ],
        by_hard_case=[
            _breakdown("hard cases", [o for o in outcomes if o.hard_case], threshold),
            _breakdown("regular", [o for o in outcomes if not o.hard_case], threshold),
        ],
        by_hard_scenario=[
            _breakdown(s, [o for o in outcomes if o.scenario == s], threshold)
            for s in hard_scenarios
        ],
        calls=len(results),
        total_cost_usd=sum(costs) if costs else None,
        mean_cost_usd=sum(costs) / len(costs) if costs else None,
        mean_latency_ms=sum(r.latency_ms for r in results) / len(results) if results else None,
        input_tokens=sum(r.input_tokens or 0 for r in results),
        output_tokens=sum(r.output_tokens or 0 for r in results),
        worst_errors=_worst_errors(outcomes),
        outcomes=outcomes,
    )


def _breakdown(name: str, outcomes: list[TicketOutcome], threshold: float) -> Breakdown:
    predicted = [o.ces for o in outcomes]
    binary = metrics.binary_metrics(
        predicted, [o.gold_effort == "high" for o in outcomes], threshold
    )
    return Breakdown(
        name=name,
        tickets=len(outcomes),
        scored=sum(o.status == "scored" for o in outcomes),
        gold_high=binary.gold_high,
        precision=binary.precision,
        recall=binary.recall,
        f1=binary.f1,
        category_accuracy=metrics.category_accuracy(
            [o.category for o in outcomes], [o.gold_category for o in outcomes]
        ),
        spearman=metrics.spearman(predicted, [o.gold_ces for o in outcomes]),
        uncertainty_rate=_uncertainty(outcomes),
        mean_abs_error=_mean_abs_error(outcomes),
    )


def _uncertainty(outcomes: list[TicketOutcome]) -> float | None:
    return metrics.uncertainty_rate([bool(o.uncertain) for o in outcomes if o.status == "scored"])


def _mean_abs_error(outcomes: list[TicketOutcome]) -> float | None:
    errors = [abs(o.ces - o.gold_ces) for o in outcomes if o.ces is not None]
    return sum(errors) / len(errors) if errors else None


def _worst_errors(outcomes: list[TicketOutcome], n: int = WORST_ERRORS) -> list[WorstError]:
    """Missed highs first (largest gold CES first), then the largest |CES - gold|."""

    def abs_error(o: TicketOutcome) -> float | None:
        return None if o.ces is None else abs(o.ces - o.gold_ces)

    missed = [o for o in outcomes if o.gold_effort == "high" and not o.predicted_high]
    missed.sort(key=lambda o: (-o.gold_ces, -(abs_error(o) or 0.0), o.ticket_id))
    missed_ids = {o.ticket_id for o in missed}
    others = [o for o in outcomes if o.ticket_id not in missed_ids and (abs_error(o) or 0.0) > 0]
    others.sort(key=lambda o: (-(abs_error(o) or 0.0), o.ticket_id))
    return [
        WorstError(
            ticket_id=o.ticket_id,
            scenario=o.scenario,
            language=o.language,
            gold_effort=o.gold_effort,
            gold_ces=o.gold_ces,
            ces=o.ces,
            abs_error=abs_error(o),
            missed_high=o.ticket_id in missed_ids,
            status=o.status,
            gold_category=o.gold_category,
            category=o.category,
            reason=o.reason if o.reason is not None else o.error,
        )
        for o in (missed + others)[:n]
    ]
