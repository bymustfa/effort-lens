"""Label five hand-written tickets with the real Laya engine and print what it said.

Needs laya, which the main virtualenv does not have:

    uv venv .venv-laya --python .venv/bin/python
    uv pip install --python .venv-laya/bin/python -e ".[laya]"
    .venv-laya/bin/python scripts/laya_smoke.py

The first run downloads the model from the Hugging Face Hub.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from effortlens.adapters.llm.laya import QUESTIONS, LayaLLM, parse_answers, render_state
from effortlens.core.models import AuthorRole, Comment, TicketHistory

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)

# (subject, [(role, body)], expected category / impact, written by hand)
TICKETS: list[tuple[str, list[tuple[str, str]], str]] = [
    (
        "Charged twice for November",
        [
            (
                "customer",
                "Hi, my card was charged twice for the November invoice. Please refund one.",
            )
        ],
        "billing / none",
    ),
    (
        "Card reader dead, cannot take payments",
        [
            ("customer", "Our card reader will not turn on. We cannot take any card payments."),
            ("agent", "Please hold the power button for 10 seconds and try again."),
            (
                "customer",
                "I already told you I did that twice. Serial is RX-4471, as I wrote before. "
                "We are losing sales every hour, this is ridiculous.",
            ),
        ],
        "hardware / blocked",
    ),
    (
        "How do I add a second user?",
        [("customer", "We just signed up. How do I invite my colleague to the account?")],
        "onboarding / none",
    ),
    (
        "Uygulama raporlarda donuyor",
        [
            (
                "customer",
                "Merhaba, uygulama günlük satış raporunu açarken donuyor. Satış yapabiliyoruz "
                "ama gün sonu raporunu alamıyoruz.",
            ),
            ("agent", "Uygulamayı güncelleyip tekrar dener misiniz?"),
            (
                "customer",
                "Güncelledim, yine aynı. Üçüncü kez yazıyorum, sipariş numarasını da daha önce "
                "verdim: 88213. Artık gerçekten sinirlendim.",
            ),
        ],
        "software / degraded",
    ),
    (
        "Fatura adresi değişikliği",
        [
            (
                "customer",
                "Merhaba, faturalarımızdaki şirket adresini güncellemek istiyoruz. Teşekkürler.",
            )
        ],
        "billing / none",
    ),
]


def _history(i: int, subject: str, messages: list[tuple[str, str]]) -> TicketHistory:
    return TicketHistory(
        ticket_id=f"smoke-{i}",
        subject=subject,
        created_at=T0,
        comments=[
            Comment(
                id=f"c{j}",
                author_role=AuthorRole(role),
                body=body,
                created_at=T0 + timedelta(hours=j),
            )
            for j, (role, body) in enumerate(messages)
        ],
    )


def main() -> None:
    import laya

    t = time.perf_counter()
    agent = laya.Agent()
    print(
        f"laya {getattr(laya, '__version__', '?')}: agent loaded in {time.perf_counter() - t:.1f}s"
    )
    llm = LayaLLM(agent=agent)

    for i, (subject, messages, expected) in enumerate(TICKETS, 1):
        history = _history(i, subject, messages)
        t = time.perf_counter()
        raw = agent.predict(render_state(history), QUESTIONS)
        seconds = time.perf_counter() - t
        print(f"\n== ticket {i}: {subject!r} (expected {expected}) {seconds:.2f}s")
        for qid, ans in raw["answers"].items():
            value = ans.get("choice", ans.get("score", ans.get("noul")))
            probs = {k: round(v, 3) for k, v in (ans.get("probabilities") or {}).items()}
            print(
                f"   {qid:24} {value!s:10} route={ans.get('route')} abstain={ans.get('abstain')} "
                f"unbound={ans.get('unbound')} set={ans.get('prediction_set')} p={probs}"
            )
        labels = parse_answers(raw)
        print(f"   -> confidence={labels.confidence} reason={labels.reason}")
        result = llm.label(history)
        print(f"   adapter: model={result.model} latency_ms={result.latency_ms}")


if __name__ == "__main__":
    main()
