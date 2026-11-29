"""FakeLLM: deterministic heuristics and simulated failures."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from effortlens.adapters.llm.fake import FakeLLM
from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import BusinessImpact, Category, TicketHistory

MakeHistory = Callable[..., TicketHistory]


def test_fake_identity_and_costs(make_history: MakeHistory) -> None:
    result = FakeLLM().label(make_history())
    assert result.model == "fake"
    assert result.prompt_version == "fake"
    assert result.cost_usd == 0.0


def test_fake_is_deterministic(make_history: MakeHistory) -> None:
    history = make_history([("customer", "We were charged twice, this is unacceptable!")])
    assert FakeLLM().label(history) == FakeLLM().label(history)


@pytest.mark.parametrize(
    ("subject", "body", "category"),
    [
        ("Invoice", "We were charged twice this month.", Category.BILLING),
        ("Printer", "The receipt printer is jammed.", Category.HARDWARE),
        ("Welcome", "How do I activate my new account?", Category.ONBOARDING),
        ("Login", "The app shows an error on login.", Category.SOFTWARE),
        ("Hello", "Thanks for the great service.", Category.OTHER),
        ("Fatura", "Bu ay iki kez ücret alındı.", Category.BILLING),
        ("Yazıcı", "Fiş yazıcısı kağıt almıyor.", Category.HARDWARE),
        ("Uygulama", "Uygulama açılırken hata veriyor.", Category.SOFTWARE),
    ],
)
def test_fake_categories(
    make_history: MakeHistory, subject: str, body: str, category: Category
) -> None:
    labels = FakeLLM().label(make_history([("customer", body)], subject=subject)).labels
    assert labels.category is category


def test_fake_impact_and_frustration(make_history: MakeHistory) -> None:
    blocked = make_history([("customer", "We cannot take payments. Unacceptable!")])
    labels = FakeLLM().label(blocked).labels
    assert labels.business_impact is BusinessImpact.BLOCKED
    assert labels.frustration == 3

    turkish = make_history([("customer", "Ödeme alamıyoruz, kasa tamamen durdu.")])
    assert FakeLLM().label(turkish).labels.business_impact is BusinessImpact.BLOCKED

    calm = make_history([("customer", "Quick question about reports.")], subject="Question")
    labels = FakeLLM().label(calm).labels
    assert labels.business_impact is BusinessImpact.NONE
    assert labels.frustration == 0


def test_fake_ignores_agent_words_for_frustration(make_history: MakeHistory) -> None:
    history = make_history(
        [("customer", "The reader is slow."), ("agent", "Unacceptable, we will fix it!")]
    )
    assert FakeLLM().label(history).labels.frustration == 0


def test_fake_repeating_info(make_history: MakeHistory) -> None:
    history = make_history(
        [
            ("customer", "The reader will not pair."),
            ("agent", "Which model is it?"),
            ("customer", "As I said, it is the one in my first message."),
        ]
    )
    assert FakeLLM().label(history).labels.customer_repeating_info is True
    assert FakeLLM().label(make_history()).labels.customer_repeating_info is False


def test_fake_fails_the_first_n_calls(make_history: MakeHistory) -> None:
    llm = FakeLLM(fail_times=2)
    for _ in range(2):
        with pytest.raises(LLMUnavailable):
            llm.label(make_history())
    assert llm.label(make_history()).model == "fake"


def test_fake_invalid(make_history: MakeHistory) -> None:
    with pytest.raises(LLMInvalidOutput):
        FakeLLM(invalid=True).label(make_history())
