"""The Markdown and JSON reports render."""

from __future__ import annotations

import json

from eval_stubs import StubLabeler, make_dataset

from effortlens.config import AppConfig
from effortlens.eval.backtest import BacktestReport, run_backtest
from effortlens.eval.report import render_markdown, to_json


def _report(runs: int = 1) -> BacktestReport:
    tickets, labels = make_dataset()
    return run_backtest(tickets, labels, StubLabeler(), AppConfig(), runs=runs)


def test_markdown_sections_and_disclaimer() -> None:
    md = render_markdown(_report())
    head = md.split("## Targets")[0]
    assert "Synthetic data" in head and "not human-labelled production data" in head
    for section in (
        "## Targets",
        "## Thresholds",
        "## Category confusion",
        "## By language",
        "## Hard cases vs regular",
        "## Hard-case scenarios",
        "## Cost and latency",
        "## Worst errors",
    ):
        assert section in md
    assert "| Recall (high) | 50.0% | >= 85.0% | **fail** |" in md
    assert "| Precision (high) | 100.0% | >= 70.0% | pass |" in md
    assert "| Consistency (mean CES range) | n/a | <= 0.50 | n/a |" in md
    assert "t-missed" in md


def test_consistency_passes_with_repeated_runs() -> None:
    md = render_markdown(_report(runs=2))
    assert "| Consistency (mean CES range) | 0.00 | <= 0.50 | pass |" in md


def test_json_round_trips() -> None:
    report = _report()
    data = json.loads(to_json(report))
    assert data["high"]["recall"] == 0.5
    assert BacktestReport.model_validate_json(to_json(report)) == report
