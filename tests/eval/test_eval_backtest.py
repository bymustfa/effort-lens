"""run_backtest with a stub labeler: no network, no model."""

from __future__ import annotations

import pytest
from eval_stubs import StubLabeler, make_dataset, make_gold, make_ticket

from effortlens.config import AppConfig
from effortlens.core.models import Category
from effortlens.eval.backtest import run_backtest
from effortlens.eval.dataset import DatasetError


def test_backtest_metrics() -> None:
    tickets, labels = make_dataset()
    report = run_backtest(tickets, labels, StubLabeler(), AppConfig(), workers=2)

    assert (report.tickets, report.scored, report.unscored, report.errors) == (5, 4, 1, 0)
    assert report.model == "stub-model" and report.prompt_version == "stub-v1"
    by_id = {o.ticket_id: o for o in report.outcomes}
    assert by_id["t-down"].ces == 6.5 and by_id["t-down"].predicted_high
    assert by_id["t-garbage"].status == "unscored" and not by_id["t-garbage"].predicted_high
    assert by_id["t-vague"].uncertain is True

    assert (report.high.tp, report.high.fp, report.high.fn) == (1, 0, 1)
    assert report.high.recall == 0.5 and report.high.precision == 1.0
    assert [m.threshold for m in report.threshold_sweep] == [4.0, 4.5, 5.0, 5.5]
    # down: hw/hw, invoice: bil/bil, vague: other/bil, missed: hw/bil.
    assert report.category_accuracy == 0.5
    assert report.confusion_matrix[Category.HARDWARE][Category.BILLING] == 1
    assert report.uncertainty_rate == 0.25
    assert report.spearman is not None

    assert report.calls == 4
    assert report.total_cost_usd == pytest.approx(0.008)
    assert report.mean_cost_usd == pytest.approx(0.002)
    assert report.mean_latency_ms == 100

    languages = {b.name: b for b in report.by_language}
    assert set(languages) == {"en", "tr"}
    assert languages["tr"].recall == 0.0
    assert [b.name for b in report.by_hard_case] == ["hard cases", "regular"]
    assert [b.name for b in report.by_hard_scenario] == ["vague_one_liner"]

    worst = report.worst_errors
    assert worst[0].ticket_id == "t-missed" and worst[0].missed_high
    assert worst[0].reason == "Simple question."
    assert all(not w.missed_high for w in worst[1:])


def test_unavailable_is_retried_then_counted_as_error() -> None:
    tickets = [make_ticket("t-flaky", "flaky one"), make_ticket("t-flaky2", "flaky two")]
    labels = [
        make_gold("t-flaky", "low", 1, Category.BILLING),
        make_gold("t-flaky2", "low", 1, None),
    ]
    llm = StubLabeler(unavailable_times=2)
    report = run_backtest(tickets, labels, llm, AppConfig(), workers=1, retry_pause=0)
    # Two failures are absorbed by the retries of the first ticket.
    assert report.errors == 0 and report.scored == 2

    llm = StubLabeler(unavailable_times=100)
    report = run_backtest(tickets, labels, llm, AppConfig(), retries=2, retry_pause=0)
    assert report.errors == 2 and report.scored == 0
    assert llm.calls == 6
    assert report.high.tp == 0 and report.spearman is None
    assert report.outcomes[0].error == "try again"
    # No call succeeded: the report must not claim the default model ran.
    assert report.model == "anthropic/claude-sonnet-5-5 (no successful calls)"


def test_runs_feed_consistency_and_limit() -> None:
    tickets, labels = make_dataset()
    llm = StubLabeler()
    report = run_backtest(tickets, labels, llm, AppConfig(), runs=3, limit=2)
    assert report.tickets == 2 and llm.calls == 6
    assert report.consistency.tickets == 2
    assert report.consistency.mean_range == 0.0
    assert report.consistency.share_within == 1.0
    assert all(len(o.ces_runs) == 3 for o in report.outcomes)


def test_pii_is_masked_before_the_model() -> None:
    tickets = [make_ticket("t-pii", "write to pat.doe@example.com")]
    labels = [make_gold("t-pii", "low", 1, Category.BILLING)]
    llm = StubLabeler()
    run_backtest(tickets, labels, llm, AppConfig())
    assert "pat.doe@example.com" not in llm.seen[0].comments[0].body

    llm = StubLabeler()
    run_backtest(tickets, labels, llm, AppConfig(mask_pii=False))
    assert "pat.doe@example.com" in llm.seen[0].comments[0].body


def test_mismatched_dataset_is_rejected() -> None:
    tickets, labels = make_dataset()
    with pytest.raises(DatasetError):
        run_backtest(tickets, labels[1:], StubLabeler(), AppConfig())
