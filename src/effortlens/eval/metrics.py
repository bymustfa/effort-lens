"""Pure metric functions for the backtest. No I/O, no model calls.

A prediction of `None` means the ticket could not be scored (invalid model
output or a provider error). It counts as "not high", which is what the
alerting would have done with it.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict
from scipy.stats import spearmanr

from effortlens.core.models import Category

DEFAULT_THRESHOLDS: tuple[float, ...] = (4.0, 4.5, 5.0, 5.5)
# A ticket's scores across runs are "consistent" when they span at most this.
CONSISTENCY_TOLERANCE = 0.5


class BinaryMetrics(BaseModel):
    """Precision, recall and F1 for the "high" class at one threshold.

    A ratio is None when it is undefined: precision with nothing predicted
    high, recall with no gold highs, F1 when both are empty.
    """

    model_config = ConfigDict(frozen=True)

    threshold: float
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float | None
    recall: float | None
    f1: float | None
    predicted_high: int
    gold_high: int


class Consistency(BaseModel):
    """How much a ticket's CES moves between repeated runs."""

    model_config = ConfigDict(frozen=True)

    tickets: int
    mean_range: float | None
    share_within: float | None
    tolerance: float = CONSISTENCY_TOLERANCE


def binary_metrics(
    predicted: Sequence[float | None], gold_high: Sequence[bool], threshold: float
) -> BinaryMetrics:
    _same_length(predicted, gold_high)
    tp = fp = fn = tn = 0
    for ces, gold in zip(predicted, gold_high, strict=True):
        pred = ces is not None and ces >= threshold
        if pred and gold:
            tp += 1
        elif pred:
            fp += 1
        elif gold:
            fn += 1
        else:
            tn += 1
    return BinaryMetrics(
        threshold=threshold,
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=_ratio(tp, tp + fp),
        recall=_ratio(tp, tp + fn),
        f1=_ratio(2 * tp, 2 * tp + fp + fn),
        predicted_high=tp + fp,
        gold_high=tp + fn,
    )


def threshold_sweep(
    predicted: Sequence[float | None],
    gold_high: Sequence[bool],
    thresholds: Sequence[float] = DEFAULT_THRESHOLDS,
) -> list[BinaryMetrics]:
    return [binary_metrics(predicted, gold_high, t) for t in thresholds]


def category_accuracy(
    predicted: Sequence[Category | None], gold: Sequence[Category | None]
) -> float | None:
    """Share of correct categories over the pairs where both sides are known."""
    pairs = _known_pairs(predicted, gold)
    if not pairs:
        return None
    return sum(p == g for p, g in pairs) / len(pairs)


def confusion_matrix(
    predicted: Sequence[Category | None], gold: Sequence[Category | None]
) -> dict[Category, dict[Category, int]]:
    """gold -> predicted -> count, with a zero for every combination."""
    matrix = {g: dict.fromkeys(Category, 0) for g in Category}
    for p, g in _known_pairs(predicted, gold):
        matrix[g][p] += 1
    return matrix


def spearman(predicted: Sequence[float | None], gold: Sequence[float]) -> float | None:
    """Rank correlation between predicted CES and gold CES, over scored tickets.

    None when fewer than two tickets are scored or one side is constant.
    """
    _same_length(predicted, gold)
    pairs = [(p, g) for p, g in zip(predicted, gold, strict=True) if p is not None]
    if len(pairs) < 2:
        return None
    xs, ys = zip(*pairs, strict=True)
    if len(set(xs)) < 2 or len(set(ys)) < 2:
        return None
    rho = float(spearmanr(xs, ys).statistic)
    return None if math.isnan(rho) else rho


def consistency(
    runs_per_ticket: Sequence[Sequence[float]], tolerance: float = CONSISTENCY_TOLERANCE
) -> Consistency:
    """Max minus min CES per ticket across runs.

    Each item holds the scored CES values of one ticket; tickets with fewer
    than two scored runs are skipped.
    """
    ranges = [max(r) - min(r) for r in runs_per_ticket if len(r) >= 2]
    if not ranges:
        return Consistency(tickets=0, mean_range=None, share_within=None, tolerance=tolerance)
    # Round away float noise such as 5.5 - 5.0000000001 before comparing.
    within = sum(round(r, 6) <= tolerance for r in ranges)
    return Consistency(
        tickets=len(ranges),
        mean_range=sum(ranges) / len(ranges),
        share_within=within / len(ranges),
        tolerance=tolerance,
    )


def uncertainty_rate(uncertain: Sequence[bool]) -> float | None:
    """Share of scored tickets flagged uncertain (confidence below the minimum)."""
    if not uncertain:
        return None
    return sum(uncertain) / len(uncertain)


def _ratio(num: int, den: int) -> float | None:
    return None if den == 0 else num / den


def _known_pairs(
    predicted: Sequence[Category | None], gold: Sequence[Category | None]
) -> list[tuple[Category, Category]]:
    _same_length(predicted, gold)
    return [(p, g) for p, g in zip(predicted, gold, strict=True) if p is not None and g is not None]


def _same_length(a: Sequence[object], b: Sequence[object]) -> None:
    if len(a) != len(b):
        raise ValueError(f"length mismatch: {len(a)} predictions, {len(b)} gold values")
