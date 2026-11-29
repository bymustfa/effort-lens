"""A deterministic stand-in for a real model, for tests, demos and dry runs.

Labels come from keyword heuristics over the customer's messages (English and
Turkish). Same ticket in, same labels out; no network, no cost.
"""

from __future__ import annotations

from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import (
    AuthorRole,
    BusinessImpact,
    Category,
    LabelResult,
    LLMLabels,
    TicketHistory,
)

# Checked in order; the first category with a hit wins.
_CATEGORY_WORDS: list[tuple[Category, tuple[str, ...]]] = [
    (
        Category.BILLING,
        (
            "invoice",
            "charge",
            "charged",
            "refund",
            "billing",
            "payment",
            "subscription",
            "fatura",
            "ücret",
            "iade",
            "ödeme",
            "abonelik",
            "tahsil",
        ),
    ),
    (
        Category.HARDWARE,
        (
            "reader",
            "printer",
            "terminal",
            "device",
            "screen",
            "cable",
            "battery",
            "scanner",
            "cihaz",
            "yazıcı",
            "okuyucu",
            "ekran",
            "kablo",
            "pil",
            "batarya",
        ),
    ),
    (
        Category.ONBOARDING,
        (
            "setup",
            "set up",
            "activate",
            "activation",
            "new account",
            "getting started",
            "kurulum",
            "aktivasyon",
            "aktif et",
            "yeni hesap",
            "başlangıç",
        ),
    ),
    (
        Category.SOFTWARE,
        (
            "app",
            "error",
            "crash",
            "bug",
            "login",
            "update",
            "sync",
            "report",
            "uygulama",
            "hata",
            "çöktü",
            "giriş",
            "güncelleme",
            "senkron",
            "rapor",
        ),
    ),
]

_BLOCKED_WORDS = (
    "cannot take payments",
    "can't take payments",
    "cannot sell",
    "can't sell",
    "store is closed",
    "completely down",
    "not working at all",
    "blocked",
    "stopped working",
    "ödeme alamıyoruz",
    "satış yapamıyoruz",
    "tamamen durdu",
    "hiç çalışmıyor",
    "kapalı",
)
_DEGRADED_WORDS = (
    "slow",
    "sometimes",
    "intermittent",
    "keeps disconnecting",
    "workaround",
    "not working",
    "doesn't work",
    "does not work",
    "broken",
    "failing",
    "yavaş",
    "bazen",
    "ara sıra",
    "kopuyor",
    "çalışmıyor",
    "bozuk",
)
_ANGER_WORDS = (
    "unacceptable",
    "ridiculous",
    "furious",
    "worst",
    "cancel",
    "lawyer",
    "!!!",
    "kabul edilemez",
    "rezalet",
    "saçmalık",
    "berbat",
    "iptal",
)
_ANNOYED_WORDS = (
    "again",
    "still",
    "frustrated",
    "annoying",
    "disappointed",
    "yine",
    "hâlâ",
    "hala",
    "sinir",
    "bıktım",
    "hayal kırıklığı",
)
_REPEAT_WORDS = (
    "as i said",
    "i already",
    "already told",
    "already sent",
    "once again",
    "again",
    "daha önce",
    "zaten",
    "tekrar",
    "yine",
)


def _has(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


class FakeLLM:
    """LLMClient double. `fail_times` and `invalid` simulate provider failures."""

    model = "fake"
    prompt_version = "fake"

    def __init__(self, fail_times: int = 0, invalid: bool = False) -> None:
        self.fail_times = fail_times
        self.invalid = invalid
        self.calls = 0

    def label(self, history: TicketHistory) -> LabelResult:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise LLMUnavailable(f"fake failure {self.calls} of {self.fail_times}")
        if self.invalid:
            raise LLMInvalidOutput("fake model returned invalid labels twice")
        return LabelResult(
            labels=self._labels(history),
            model=self.model,
            prompt_version=self.prompt_version,
            latency_ms=0,
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,
        )

    @staticmethod
    def _labels(history: TicketHistory) -> LLMLabels:
        said = [
            c.body.casefold()
            for c in history.comments
            if c.public and c.author_role is AuthorRole.CUSTOMER
        ]
        text = " ".join([history.subject.casefold(), *said])

        category, hits = Category.OTHER, 0
        for candidate, words in _CATEGORY_WORDS:
            hits = sum(w in text for w in words)
            if hits:
                category = candidate
                break

        if _has(text, _BLOCKED_WORDS):
            impact = BusinessImpact.BLOCKED
        elif _has(text, _DEGRADED_WORDS):
            impact = BusinessImpact.DEGRADED
        else:
            impact = BusinessImpact.NONE

        customer_text = " ".join(said)
        if _has(customer_text, _ANGER_WORDS):
            frustration = 3
        elif _has(customer_text, _ANNOYED_WORDS):
            frustration = 2
        elif len(said) >= 3:
            frustration = 1
        else:
            frustration = 0

        repeating = len(said) >= 2 and _has(" ".join(said[1:]), _REPEAT_WORDS)
        confidence = 0.4 if category is Category.OTHER else min(0.9, 0.6 + 0.1 * hits)
        return LLMLabels(
            category=category,
            business_impact=impact,
            frustration=frustration,
            customer_repeating_info=repeating,
            confidence=round(confidence, 2),
            reason=f"Keyword heuristics: {category.value} topic, {impact.value} impact.",
        )
