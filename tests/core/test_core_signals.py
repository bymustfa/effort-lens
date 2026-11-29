from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from effortlens.core.models import AuthorRole, Comment, PreviousTicket, TicketHistory
from effortlens.core.signals import extract_signals, subject_similarity

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
MakeHistory = Callable[..., TicketHistory]


def _at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def _comment(i: int, role: str, hours: float, *, public: bool = True) -> Comment:
    return Comment(
        id=f"c{i}",
        author_role=AuthorRole(role),
        body="x",
        created_at=_at(hours),
        public=public,
        channel="email",
    )


def _history(comments: list[Comment], **fields: object) -> TicketHistory:
    return TicketHistory(
        ticket_id="1001",
        subject="Card reader keeps disconnecting",
        created_at=T0,
        comments=comments,
        **fields,  # type: ignore[arg-type]
    )


# --- counts -----------------------------------------------------------------


def test_counts_only_public_customer_comments(make_history: MakeHistory) -> None:
    h = make_history(
        [
            ("customer", "a"),
            ("agent", "b"),
            ("customer", "c"),
            ("system", "d"),
            ("customer", "e"),
        ]
    )
    assert extract_signals(h, _at(5)).customer_message_count == 3


def test_private_customer_comment_is_not_counted() -> None:
    h = _history([_comment(1, "customer", 0), _comment(2, "customer", 1, public=False)])
    assert extract_signals(h, _at(2)).customer_message_count == 1


def test_transfers_and_reopen(make_history: MakeHistory) -> None:
    h = make_history(transfers=[_at(1), _at(2), _at(3)], reopens=[_at(4)])
    s = extract_signals(h, _at(5))
    assert s.transfer_count == 3
    assert s.reopened is True


def test_empty_history_gives_zero_signals(make_history: MakeHistory) -> None:
    h = make_history([("agent", "Hello")])
    s = extract_signals(h, _at(100))
    assert s.customer_message_count == 0
    assert s.transfer_count == 0
    assert s.reopened is False
    assert s.channel_switch is False
    assert s.max_wait_hours == 0.0
    assert s.repeat_topic_30d is False


def test_no_comments_at_all() -> None:
    s = extract_signals(_history([]), _at(10))
    assert s.max_wait_hours == 0.0
    assert s.customer_message_count == 0


# --- channel switch ---------------------------------------------------------


def test_channel_switch_when_customer_uses_two_channels(make_history: MakeHistory) -> None:
    h = make_history([("customer", "a", 0, "email"), ("customer", "b", 1, "chat")])
    assert extract_signals(h, _at(2)).channel_switch is True


def test_same_channel_is_no_switch(make_history: MakeHistory) -> None:
    h = make_history([("customer", "a", 0, "email"), ("customer", "b", 1, "email")])
    assert extract_signals(h, _at(2)).channel_switch is False


def test_missing_channel_is_not_a_switch(make_history: MakeHistory) -> None:
    h = make_history([("customer", "a", 0, "email"), ("customer", "b", 1, None)])
    assert extract_signals(h, _at(2)).channel_switch is False


def test_agent_channel_does_not_count(make_history: MakeHistory) -> None:
    h = make_history([("customer", "a", 0, "email"), ("agent", "b", 1, "phone")])
    assert extract_signals(h, _at(2)).channel_switch is False


# --- wait -------------------------------------------------------------------


def test_wait_ends_at_agent_reply(make_history: MakeHistory) -> None:
    h = make_history([("customer", "a", 0), ("agent", "b", 5)])
    assert extract_signals(h, _at(100)).max_wait_hours == pytest.approx(5.0)


def test_wait_starts_at_first_customer_message_of_the_stretch(
    make_history: MakeHistory,
) -> None:
    h = make_history([("customer", "a", 0), ("customer", "b", 3), ("agent", "c", 10)])
    assert extract_signals(h, _at(100)).max_wait_hours == pytest.approx(10.0)


def test_longest_of_several_stretches(make_history: MakeHistory) -> None:
    h = make_history(
        [
            ("customer", "a", 0),
            ("agent", "b", 2),
            ("customer", "c", 3),
            ("agent", "d", 30),
            ("customer", "e", 31),
            ("agent", "f", 32),
        ]
    )
    assert extract_signals(h, _at(100)).max_wait_hours == pytest.approx(27.0)


def test_unanswered_wait_runs_until_now(make_history: MakeHistory) -> None:
    h = make_history([("customer", "a", 0)])
    assert extract_signals(h, _at(24)).max_wait_hours == pytest.approx(24.0)


def test_unanswered_wait_on_solved_ticket_ends_at_last_comment(
    make_history: MakeHistory,
) -> None:
    h = make_history([("customer", "a", 0), ("customer", "b", 4)], status="solved")
    assert extract_signals(h, _at(500)).max_wait_hours == pytest.approx(4.0)


def test_closed_status_is_case_insensitive(make_history: MakeHistory) -> None:
    h = make_history([("customer", "a", 0), ("system", "closing", 6)], status="Closed")
    assert extract_signals(h, _at(500)).max_wait_hours == pytest.approx(6.0)


def test_internal_note_does_not_end_wait() -> None:
    h = _history(
        [
            _comment(1, "customer", 0),
            _comment(2, "agent", 2, public=False),
            _comment(3, "agent", 8),
        ]
    )
    assert extract_signals(h, _at(100)).max_wait_hours == pytest.approx(8.0)


def test_agent_message_before_customer_starts_nothing(make_history: MakeHistory) -> None:
    h = make_history([("agent", "Hi", 0), ("customer", "a", 10), ("agent", "b", 12)])
    assert extract_signals(h, _at(100)).max_wait_hours == pytest.approx(2.0)


# --- repeat topic -----------------------------------------------------------


def _prev(subject: str, days_before: float, pid: str = "900") -> PreviousTicket:
    return PreviousTicket(id=pid, subject=subject, created_at=T0 - timedelta(days=days_before))


def test_repeat_topic_within_30_days(make_history: MakeHistory) -> None:
    h = make_history(previous_tickets=[_prev("Re: card reader disconnecting", 10)])
    assert extract_signals(h, _at(1)).repeat_topic_30d is True


def test_repeat_topic_exactly_30_days_counts(make_history: MakeHistory) -> None:
    h = make_history(previous_tickets=[_prev("Card reader keeps disconnecting", 30)])
    assert extract_signals(h, _at(1)).repeat_topic_30d is True


def test_repeat_topic_older_than_30_days_ignored(make_history: MakeHistory) -> None:
    h = make_history(previous_tickets=[_prev("Card reader keeps disconnecting", 30.01)])
    assert extract_signals(h, _at(1)).repeat_topic_30d is False


def test_repeat_topic_future_ticket_ignored(make_history: MakeHistory) -> None:
    h = make_history(previous_tickets=[_prev("Card reader keeps disconnecting", -1)])
    assert extract_signals(h, _at(1)).repeat_topic_30d is False


def test_repeat_topic_ignores_the_ticket_itself(make_history: MakeHistory) -> None:
    h = make_history(previous_tickets=[_prev("Card reader keeps disconnecting", 1, pid="1001")])
    assert extract_signals(h, _at(1)).repeat_topic_30d is False


def test_different_subject_is_no_repeat(make_history: MakeHistory) -> None:
    h = make_history(previous_tickets=[_prev("Invoice address change", 3)])
    assert extract_signals(h, _at(1)).repeat_topic_30d is False


def test_turkish_repeat_topic(make_history: MakeHistory) -> None:
    h = make_history(
        subject="Ödeme cihazı bağlantı sorunu",
        previous_tickets=[_prev("YNT: ÖDEME CİHAZI BAĞLANTI SORUNU!", 5)],
    )
    # "YNT" is not a stripped prefix, but it is only one token of five.
    assert extract_signals(h, _at(1)).repeat_topic_30d is True


# --- subject similarity -----------------------------------------------------


def test_identical_subjects() -> None:
    assert subject_similarity("Card reader broken", "card reader broken") == 1.0


def test_reply_prefixes_and_punctuation_are_dropped() -> None:
    assert subject_similarity("RE: Fwd: FW: Card reader, broken!!", "Card reader broken") == 1.0


def test_short_tokens_are_dropped() -> None:
    # "is", "my", "a" are shorter than 3 characters.
    assert subject_similarity("my reader is a brick", "reader brick") == 1.0


def test_jaccard_value() -> None:
    # {card, reader, broken} vs {card, reader, missing}: 2 / 4.
    assert subject_similarity("card reader broken", "card reader missing") == 0.5


def test_below_half_is_not_similar() -> None:
    # {card, reader, broken, again} vs {card, terminal, missing}: 1 / 6.
    assert subject_similarity("card reader broken again", "card terminal missing") < 0.5


def test_empty_subjects_are_not_similar() -> None:
    assert subject_similarity("", "") == 0.0
    assert subject_similarity("Re: ok", "ok") == 0.0


def test_turkish_dotted_capital_i() -> None:
    # Plain lower() / casefold() would turn "İ" into "i" + a combining dot.
    assert subject_similarity("İADE TALEBİ", "iade talebi") == 1.0


def test_turkish_dotless_i_and_missing_diacritics() -> None:
    assert subject_similarity("Fatura ödemesi yapılamıyor", "FATURA ODEMESI YAPILAMIYOR") == 1.0


def test_turkish_partial_overlap() -> None:
    # {şifre, sıfırlama, çalışmıyor} vs {şifre, sıfırlama, maili, gelmedi}: 2 / 5.
    assert subject_similarity(
        "Şifre sıfırlama çalışmıyor", "Şifre sıfırlama maili gelmedi"
    ) == pytest.approx(0.4)
