from __future__ import annotations

from pathlib import Path

import pytest

from effortlens.config import AppConfig, load_config
from effortlens.core.models import BusinessImpact, Category, LabelResult, LLMLabels, Signals
from effortlens.core.scoring import compute_score

BREAKDOWN_KEYS = [
    "base",
    "customer_messages",
    "transfers",
    "repeat_topic",
    "reopen",
    "channel_switch",
    "wait",
    "impact",
    "frustration",
    "repeating_info",
]

EXAMPLE_CONFIG = Path(__file__).resolve().parents[2] / "config.example.yaml"


def label(
    *,
    category: Category = Category.HARDWARE,
    impact: BusinessImpact = BusinessImpact.NONE,
    frustration: int = 0,
    repeating: bool = False,
    confidence: float = 0.9,
) -> LabelResult:
    return LabelResult(
        labels=LLMLabels(
            category=category,
            business_impact=impact,
            frustration=frustration,
            customer_repeating_info=repeating,
            confidence=confidence,
            reason="test",
        ),
        model="fake-model",
        prompt_version="v-test",
    )


@pytest.fixture
def config() -> AppConfig:
    return AppConfig()


def test_minimal_ticket_scores_base_only(config: AppConfig) -> None:
    r = compute_score("1", Signals(customer_message_count=1), label(), config)
    assert r.ces == 1.0
    assert list(r.breakdown) == BREAKDOWN_KEYS
    assert r.breakdown["base"] == 1.0
    assert all(v == 0.0 for k, v in r.breakdown.items() if k != "base")


def test_breakdown_order_and_sum(config: AppConfig) -> None:
    s = Signals(
        customer_message_count=4,
        transfer_count=1,
        repeat_topic_30d=True,
        max_wait_hours=2,
    )
    r = compute_score("1", s, label(impact=BusinessImpact.DEGRADED, frustration=1), config)
    assert list(r.breakdown) == BREAKDOWN_KEYS
    assert sum(r.breakdown.values()) == pytest.approx(r.ces)
    assert r.ces == 1 + 1.5 + 0.75 + 1.0 + 1.0 + 0.5


def test_metadata_comes_from_label(config: AppConfig) -> None:
    lab = label()
    r = compute_score("T-9", Signals(), lab, config)
    assert r.ticket_id == "T-9"
    assert r.model == "fake-model"
    assert r.prompt_version == "v-test"
    assert r.labels == lab.labels


@pytest.mark.parametrize(("count", "points"), [(2, 0.0), (3, 1.5), (7, 1.5)])
def test_customer_messages_threshold(config: AppConfig, count: int, points: float) -> None:
    r = compute_score("1", Signals(customer_message_count=count), label(), config)
    assert r.breakdown["customer_messages"] == points


@pytest.mark.parametrize(("count", "points"), [(0, 0.0), (1, 0.75), (2, 1.5), (3, 2.0), (9, 2.0)])
def test_transfers_are_capped(config: AppConfig, count: int, points: float) -> None:
    r = compute_score("1", Signals(transfer_count=count), label(), config)
    assert r.breakdown["transfers"] == points


@pytest.mark.parametrize(("hours", "points"), [(23.9, 0.0), (24.0, 0.0), (24.01, 0.5)])
def test_wait_must_exceed_minimum(config: AppConfig, hours: float, points: float) -> None:
    r = compute_score("1", Signals(max_wait_hours=hours), label(), config)
    assert r.breakdown["wait"] == points


def test_boolean_signals(config: AppConfig) -> None:
    s = Signals(repeat_topic_30d=True, reopened=True, channel_switch=True)
    r = compute_score("1", s, label(repeating=True), config)
    assert r.breakdown["repeat_topic"] == 1.0
    assert r.breakdown["reopen"] == 1.0
    assert r.breakdown["channel_switch"] == 0.5
    assert r.breakdown["repeating_info"] == 0.5
    assert r.ces == 4.0


@pytest.mark.parametrize(
    ("impact", "points"),
    [(BusinessImpact.NONE, 0.0), (BusinessImpact.DEGRADED, 1.0), (BusinessImpact.BLOCKED, 2.0)],
)
def test_impact_weights(config: AppConfig, impact: BusinessImpact, points: float) -> None:
    assert compute_score("1", Signals(), label(impact=impact), config).breakdown["impact"] == points


@pytest.mark.parametrize(("level", "points"), [(0, 0.0), (1, 0.5), (3, 1.5)])
def test_frustration_scales(config: AppConfig, level: int, points: float) -> None:
    r = compute_score("1", Signals(), label(frustration=level), config)
    assert r.breakdown["frustration"] == points


def test_score_is_capped_at_seven_but_breakdown_is_not(config: AppConfig) -> None:
    s = Signals(
        customer_message_count=10,
        transfer_count=5,
        repeat_topic_30d=True,
        reopened=True,
        channel_switch=True,
        max_wait_hours=100,
    )
    r = compute_score(
        "1", s, label(impact=BusinessImpact.BLOCKED, frustration=3, repeating=True), config
    )
    assert r.ces == 7.0
    assert sum(r.breakdown.values()) == pytest.approx(11.5)


def test_ces_is_rounded_to_two_decimals() -> None:
    config = AppConfig.model_validate({"weights": {"transfer_each": 0.3333, "transfer_max": 5}})
    r = compute_score("1", Signals(transfer_count=1), label(), config)
    assert r.ces == 1.33


def test_custom_weights_are_used() -> None:
    config = AppConfig.model_validate(
        {"weights": {"customer_messages_min": 2, "customer_messages": 2.0, "impact": {"none": 0.5}}}
    )
    r = compute_score("1", Signals(customer_message_count=2), label(), config)
    assert r.breakdown["customer_messages"] == 2.0
    assert r.breakdown["impact"] == 0.5


def test_impact_missing_from_config_scores_zero() -> None:
    config = AppConfig.model_validate({"weights": {"impact": {"none": 0}}})
    r = compute_score("1", Signals(), label(impact=BusinessImpact.BLOCKED), config)
    assert r.breakdown["impact"] == 0.0


@pytest.mark.parametrize(("confidence", "uncertain"), [(0.59, True), (0.6, False), (0.95, False)])
def test_uncertainty_floor(config: AppConfig, confidence: float, uncertain: bool) -> None:
    r = compute_score("1", Signals(), label(confidence=confidence), config)
    assert r.uncertain is uncertain


def test_example_config_loads_with_same_weights_as_defaults() -> None:
    assert load_config(EXAMPLE_CONFIG).weights == AppConfig().weights
