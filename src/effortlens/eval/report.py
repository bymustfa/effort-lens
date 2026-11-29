"""Render a BacktestReport as Markdown or JSON."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from effortlens.core.models import Category
from effortlens.eval.backtest import BacktestReport, Breakdown
from effortlens.eval.metrics import BinaryMetrics

DISCLAIMER = (
    "> **Synthetic data.** Unless you ran this on your own tickets, the dataset is the "
    "generated Northwind POS demo: fictional tickets labelled from the scenario templates "
    "that produced them, not human-labelled production data. Treat the numbers as a "
    "regression check, not as accuracy you can expect in production."
)


@dataclass(frozen=True)
class Target:
    name: str
    value: Callable[[BacktestReport], float | None]
    limit: float
    # True: the measured value must be at least `limit`; False: at most.
    at_least: bool
    percent: bool = True


TARGETS: tuple[Target, ...] = (
    Target("Recall (high)", lambda r: r.high.recall, 0.85, at_least=True),
    Target("Precision (high)", lambda r: r.high.precision, 0.70, at_least=True),
    Target("Category accuracy", lambda r: r.category_accuracy, 0.90, at_least=True),
    Target("Spearman (CES vs gold)", lambda r: r.spearman, 0.6, at_least=True, percent=False),
    Target(
        "Consistency (mean CES range)",
        lambda r: r.consistency.mean_range,
        0.5,
        at_least=False,
        percent=False,
    ),
    Target("Uncertainty rate", lambda r: r.uncertainty_rate, 0.15, at_least=False),
)


def render_markdown(report: BacktestReport) -> str:
    lines = [
        "# EffortLens backtest",
        "",
        DISCLAIMER,
        "",
        f"- Model: `{report.model}`, prompt `{report.prompt_version}`",
        f"- Tickets: {report.tickets} ({report.scored} scored, {report.unscored} unscored, "
        f"{report.errors} errors), {report.runs} run(s) each",
        f"- High threshold: CES >= {report.threshold:g}; uncertain below confidence "
        f"{report.min_confidence:g}",
        f"- PII masked before the model: {'yes' if report.mask_pii else 'no'}",
        f"- Generated: {report.generated_at:%Y-%m-%d %H:%M} UTC",
        "",
        "## Targets",
        "",
        "| Metric | Measured | Target | Result |",
        "|---|---:|---:|---|",
    ]
    for t in TARGETS:
        value = t.value(report)
        fmt = _pct if t.percent else _num
        sign = ">=" if t.at_least else "<="
        lines.append(f"| {t.name} | {fmt(value)} | {sign} {fmt(t.limit)} | {_verdict(t, value)} |")
    if report.runs == 1:
        lines += ["", "Consistency needs `runs >= 2`; it is n/a for a single run."]

    lines += ["", "## Thresholds", "", *_threshold_table(report.threshold_sweep)]
    lines += [
        "",
        "## Score quality",
        "",
        f"- Mean |CES - gold|: {_num(report.mean_abs_error)}",
        f"- Consistency: {report.consistency.tickets} tickets with >= 2 runs, "
        f"{_pct(report.consistency.share_within)} within {report.consistency.tolerance:g}",
    ]
    lines += ["", "## Category confusion", "", *_confusion(report)]
    lines += ["", "## By language", "", *_breakdown_table(report.by_language)]
    lines += ["", "## Hard cases vs regular", "", *_breakdown_table(report.by_hard_case)]
    if report.by_hard_scenario:
        lines += ["", "## Hard-case scenarios", "", *_breakdown_table(report.by_hard_scenario)]
    lines += ["", "## Cost and latency", "", *_cost(report)]
    lines += ["", "## Worst errors", "", *_worst(report)]
    return "\n".join(lines) + "\n"


def to_json(report: BacktestReport) -> str:
    return report.model_dump_json(indent=2)


def _verdict(target: Target, value: float | None) -> str:
    if value is None:
        return "n/a"
    ok = value >= target.limit if target.at_least else value <= target.limit
    return "pass" if ok else "**fail**"


def _threshold_table(rows: list[BinaryMetrics]) -> list[str]:
    out = [
        "| Threshold | Predicted high | TP | FP | FN | Precision | Recall | F1 |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for m in rows:
        out.append(
            f"| {m.threshold:g} | {m.predicted_high} | {m.tp} | {m.fp} | {m.fn} | "
            f"{_pct(m.precision)} | {_pct(m.recall)} | {_pct(m.f1)} |"
        )
    return out


def _confusion(report: BacktestReport) -> list[str]:
    cats = list(Category)
    out = [
        "Rows are gold, columns are predicted. Unscored tickets are left out.",
        "",
        "| gold \\ predicted | " + " | ".join(c.value for c in cats) + " |",
        "|---|" + "---:|" * len(cats),
    ]
    for g in cats:
        row = report.confusion_matrix.get(g, {})
        out.append(f"| {g.value} | " + " | ".join(str(row.get(p, 0)) for p in cats) + " |")
    return out


def _breakdown_table(rows: list[Breakdown]) -> list[str]:
    out = [
        "| Slice | Tickets | Scored | Gold high | Precision | Recall | Category acc. | "
        "Spearman | Uncertain | Mean abs. error |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for b in rows:
        out.append(
            f"| {b.name} | {b.tickets} | {b.scored} | {b.gold_high} | {_pct(b.precision)} | "
            f"{_pct(b.recall)} | {_pct(b.category_accuracy)} | {_num(b.spearman)} | "
            f"{_pct(b.uncertainty_rate)} | {_num(b.mean_abs_error)} |"
        )
    return out


def _cost(report: BacktestReport) -> list[str]:
    total = "n/a" if report.total_cost_usd is None else f"${report.total_cost_usd:.4f}"
    mean = "n/a" if report.mean_cost_usd is None else f"${report.mean_cost_usd:.5f}"
    latency = "n/a" if report.mean_latency_ms is None else f"{report.mean_latency_ms:.0f} ms"
    return [
        f"- Model calls: {report.calls}",
        f"- Total cost: {total} (mean {mean} per call)",
        f"- Mean latency: {latency}",
        f"- Tokens: {report.input_tokens} in, {report.output_tokens} out",
    ]


def _worst(report: BacktestReport) -> list[str]:
    if not report.worst_errors:
        return ["None."]
    out = [
        "Missed highs first, then the largest |CES - gold|.",
        "",
        "| Ticket | Scenario | Gold | CES | Category (gold / predicted) | Model reason |",
        "|---|---|---:|---:|---|---|",
    ]
    for w in report.worst_errors:
        gold = f"{w.gold_ces} ({w.gold_effort})"
        ces = w.status if w.ces is None else f"{w.ces:g}"
        if w.missed_high:
            ces += " missed"
        cats = f"{_cat(w.gold_category)} / {_cat(w.category)}"
        out.append(
            f"| {w.ticket_id} | {w.scenario} | {gold} | {ces} | {cats} | {_cell(w.reason)} |"
        )
    return out


def _cat(c: Category | None) -> str:
    return "-" if c is None else c.value


def _cell(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(text.split()).replace("|", "\\|")


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.1%}"


def _num(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.2f}"
