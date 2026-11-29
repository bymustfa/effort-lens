"""The committed demo dataset is consistent with what the docs promise."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from effortlens.core.models import TicketHistory
from effortlens.eval.dataset import (
    DatasetError,
    GoldLabel,
    load_dataset,
    validate_dataset,
)

DEMO = Path(__file__).resolve().parents[2] / "data" / "demo"


@pytest.fixture(scope="module")
def demo() -> tuple[list[TicketHistory], list[GoldLabel]]:
    return load_dataset(DEMO / "tickets.jsonl", DEMO / "labels.jsonl")


def test_ids_unique_and_matching(demo: tuple[list[TicketHistory], list[GoldLabel]]) -> None:
    tickets, labels = demo
    ids = [t.ticket_id for t in tickets]
    assert len(ids) == len(set(ids))
    assert ids == [g.ticket_id for g in labels]
    assert 280 <= len(ids) <= 330


def test_band_mix(demo: tuple[list[TicketHistory], list[GoldLabel]]) -> None:
    _, labels = demo
    share = {k: v / len(labels) for k, v in Counter(g.effort for g in labels).items()}
    assert share["low"] == pytest.approx(0.55, abs=0.05)
    assert share["medium"] == pytest.approx(0.25, abs=0.05)
    assert share["high"] == pytest.approx(0.20, abs=0.05)


def test_gold_ces_agrees_with_band(demo: tuple[list[TicketHistory], list[GoldLabel]]) -> None:
    _, labels = demo
    ranges = {"low": (1, 2), "medium": (3, 4), "high": (5, 7)}
    for g in labels:
        lo, hi = ranges[g.effort]
        assert lo <= g.gold_ces <= hi, g.ticket_id


def test_turkish_share(demo: tuple[list[TicketHistory], list[GoldLabel]]) -> None:
    tickets, labels = demo
    tr = [t for t, g in zip(tickets, labels, strict=True) if g.language == "tr"]
    assert 0.12 <= len(tr) / len(labels) <= 0.20
    text = " ".join(c.body for t in tr for c in t.comments)
    assert set("çğıöşü") <= set(text)


def test_hard_cases(demo: tuple[list[TicketHistory], list[GoldLabel]]) -> None:
    _, labels = demo
    hard = [g for g in labels if g.hard_case]
    assert len(hard) >= 40
    slugs = {g.scenario for g in hard}
    for needed in (
        "polite_blocked",
        "furious_cosmetic",
        "long_friendly_thread",
        "short_repeat_contact",
        "repeat_after_transfer",
        "sarcasm_low",
        "mixed_language_low",
        "ambiguous_double_charge",
        "vague_one_liner",
    ):
        assert needed in slugs


def test_demo_tickets(demo: tuple[list[TicketHistory], list[GoldLabel]]) -> None:
    tickets, labels = demo
    by_id = {t.ticket_id: (t, g) for t, g in zip(tickets, labels, strict=True)}
    first, first_gold = by_id["demo-first-contact"]
    assert first_gold.effort == "low"
    assert len(first.comments) == 1
    esc, esc_gold = by_id["demo-escalation"]
    assert esc_gold.effort == "high"
    assert esc_gold.category == "hardware" and esc_gold.business_impact == "blocked"
    assert len(esc.transfers) == 2
    assert sum(c.author_role == "customer" for c in esc.comments) == 3


def test_datetimes_are_aware(demo: tuple[list[TicketHistory], list[GoldLabel]]) -> None:
    tickets, _ = demo
    for t in tickets:
        stamps = [t.created_at, *t.transfers, *t.reopens]
        stamps += [c.created_at for c in t.comments]
        stamps += [p.created_at for p in t.previous_tickets]
        assert all(s.tzinfo is not None for s in stamps), t.ticket_id
        times = [c.created_at for c in t.comments]
        assert times == sorted(times), t.ticket_id


def test_contact_details_are_fictional(
    demo: tuple[list[TicketHistory], list[GoldLabel]],
) -> None:
    tickets, _ = demo
    text = " ".join(c.body for t in tickets for c in t.comments)
    emails = set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text))
    assert emails and all(e.endswith("@example.com") for e in emails)
    assert "555-01" in text


def test_validate_dataset_reports_problems() -> None:
    tickets, labels = load_dataset(DEMO / "tickets.jsonl", DEMO / "labels.jsonl")
    with pytest.raises(DatasetError, match="tickets without a label"):
        validate_dataset(tickets, labels[1:])
    with pytest.raises(DatasetError, match="duplicate label ids"):
        validate_dataset(tickets, [*labels, labels[0]])
    with pytest.raises(DatasetError, match="labels without a ticket"):
        validate_dataset(tickets[1:], labels)
