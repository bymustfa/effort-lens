"""Metrics on small hand-computed examples."""

from __future__ import annotations

import math

import pytest

from effortlens.core.models import Category
from effortlens.eval import metrics


def test_binary_metrics_counts_and_ratios() -> None:
    # pred high: 5.0, 6.0, 5.5 | gold high: 1st, 2nd, 4th
    predicted = [5.0, 6.0, 3.0, 4.9, 5.5]
    gold = [True, True, False, True, False]
    m = metrics.binary_metrics(predicted, gold, 5.0)
    assert (m.tp, m.fp, m.fn, m.tn) == (2, 1, 1, 1)
    assert m.precision == pytest.approx(2 / 3)
    assert m.recall == pytest.approx(2 / 3)
    assert m.f1 == pytest.approx(2 / 3)
    assert (m.predicted_high, m.gold_high) == (3, 3)


def test_threshold_is_inclusive() -> None:
    assert metrics.binary_metrics([5.0], [True], 5.0).tp == 1


def test_unscored_counts_as_not_high() -> None:
    m = metrics.binary_metrics([None, None], [True, False], 5.0)
    assert (m.tp, m.fp, m.fn, m.tn) == (0, 0, 1, 1)


def test_no_predicted_highs_leaves_precision_undefined() -> None:
    m = metrics.binary_metrics([1.0, 2.0], [True, False], 5.0)
    assert m.precision is None
    assert m.recall == 0.0
    assert m.f1 == 0.0


def test_no_gold_highs_leaves_recall_undefined() -> None:
    m = metrics.binary_metrics([6.0, 2.0], [False, False], 5.0)
    assert m.recall is None
    assert m.precision == 0.0
    assert m.f1 == 0.0


def test_nothing_high_anywhere() -> None:
    m = metrics.binary_metrics([1.0], [False], 5.0)
    assert (m.precision, m.recall, m.f1) == (None, None, None)


def test_length_mismatch_raises() -> None:
    with pytest.raises(ValueError):
        metrics.binary_metrics([1.0], [True, False], 5.0)


def test_threshold_sweep_default_thresholds() -> None:
    rows = metrics.threshold_sweep([4.0, 4.5, 5.0, 5.5], [True, True, True, True])
    assert [r.threshold for r in rows] == [4.0, 4.5, 5.0, 5.5]
    assert [r.tp for r in rows] == [4, 3, 2, 1]


def test_category_accuracy_and_confusion() -> None:
    pred = [Category.BILLING, Category.SOFTWARE, None, Category.HARDWARE]
    gold = [Category.BILLING, Category.BILLING, Category.BILLING, None]
    # Only the first two pairs are known on both sides.
    assert metrics.category_accuracy(pred, gold) == 0.5
    matrix = metrics.confusion_matrix(pred, gold)
    assert matrix[Category.BILLING][Category.BILLING] == 1
    assert matrix[Category.BILLING][Category.SOFTWARE] == 1
    assert sum(sum(row.values()) for row in matrix.values()) == 2
    assert set(matrix) == set(Category)
    assert all(set(row) == set(Category) for row in matrix.values())


def test_category_accuracy_empty() -> None:
    assert metrics.category_accuracy([None], [Category.OTHER]) is None


def test_spearman_with_ties() -> None:
    # Ranks with a tie: x = [1, 2.5, 2.5, 4], y = [1, 2, 3, 4] -> rho = sqrt(0.9).
    rho = metrics.spearman([1.0, 2.0, 2.0, 3.0], [1, 2, 3, 4])
    assert rho == pytest.approx(math.sqrt(0.9))


def test_spearman_perfect_and_reversed() -> None:
    assert metrics.spearman([1.0, 2.0, 3.0], [1, 2, 3]) == pytest.approx(1.0)
    assert metrics.spearman([3.0, 2.0, 1.0], [1, 2, 3]) == pytest.approx(-1.0)


def test_spearman_undefined_cases() -> None:
    assert metrics.spearman([None, 2.0], [1, 2]) is None
    assert metrics.spearman([3.0, 3.0, 3.0], [1, 2, 3]) is None
    assert metrics.spearman([], []) is None


def test_consistency() -> None:
    c = metrics.consistency([[5.0, 5.5], [3.0, 4.0, 3.5], [2.0], []])
    # Ranges 0.5 and 1.0; single-run tickets are skipped.
    assert c.tickets == 2
    assert c.mean_range == pytest.approx(0.75)
    assert c.share_within == 0.5


def test_consistency_without_repeats() -> None:
    c = metrics.consistency([[5.0], [2.0]])
    assert (c.tickets, c.mean_range, c.share_within) == (0, None, None)


def test_uncertainty_rate() -> None:
    assert metrics.uncertainty_rate([True, False, False, False]) == 0.25
    assert metrics.uncertainty_rate([]) is None
