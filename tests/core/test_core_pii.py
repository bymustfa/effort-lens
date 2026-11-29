from __future__ import annotations

from datetime import UTC, datetime

import pytest

from effortlens.core.models import AuthorRole, Comment, PreviousTicket, TicketHistory
from effortlens.core.pii import mask_history, mask_text

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)

# Published test values, not real people.
VISA = "4111 1111 1111 1111"
MASTERCARD = "5555555555554444"
TR_IBAN = "TR33 0006 1005 1978 6457 8413 26"
TCKN = "10000000146"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Write to ali.veli@example.com please", "Write to [EMAIL] please"),
        ("mail: first.last+tag@sub.example.co.uk.", "mail: [EMAIL]."),
        ("adres: ayşe.öztürk@örnek.com.tr", "adres: [EMAIL]"),
    ],
)
def test_emails(text: str, expected: str) -> None:
    assert mask_text(text) == expected


@pytest.mark.parametrize(
    "phone",
    [
        "+90 532 123 45 67",
        "+90 (532) 123 45 67",
        "+905321234567",
        "+90-532-123-45-67",
        "0090 532 123 45 67",
        "0532 123 45 67",
        "05321234567",
        "0 (532) 123-45-67",
        "(0532) 123 45 67",
        "0212 123 45 67",
        "532 123 45 67",
        "(532) 123 45 67",
        "+44 20 7946 0958",
        "+1 (415) 555-2671",
        "+49 30 901820",
    ],
)
def test_phones(phone: str) -> None:
    assert mask_text(f"Beni {phone} numaradan arayın") == "Beni [PHONE] numaradan arayın"


def test_phone_at_end_of_sentence() -> None:
    assert mask_text("Call me on +90 532 123 45 67.") == "Call me on [PHONE]."


def test_phone_followed_by_a_year_keeps_the_year() -> None:
    assert mask_text("+90 532 123 45 67 2026") == "[PHONE] 2026"


@pytest.mark.parametrize(
    "card",
    [VISA, MASTERCARD, "4111-1111-1111-1111", "378282246310005", "6011 0009 9013 9424"],
)
def test_cards(card: str) -> None:
    assert mask_text(f"kart {card} ile ödedim") == "kart [CARD] ile ödedim"


def test_card_followed_by_other_number_keeps_it() -> None:
    assert mask_text(f"{VISA} 12") == "[CARD] 12"


@pytest.mark.parametrize(
    "number",
    [
        "4111111111111112",  # fails Luhn
        "1234567890123456",  # fails Luhn
        "4111 1111 1111",  # 12 digits, too short
    ],
)
def test_non_luhn_or_short_numbers_are_not_cards(number: str) -> None:
    assert mask_text(f"ref {number}") == f"ref {number}"


@pytest.mark.parametrize(
    "iban",
    [TR_IBAN, TR_IBAN.replace(" ", ""), "GB82 WEST 1234 5698 7654 32", "DE89370400440532013000"],
)
def test_ibans(iban: str) -> None:
    assert mask_text(f"IBAN: {iban} adresine") == "IBAN: [IBAN] adresine"


def test_iban_followed_by_words() -> None:
    assert mask_text(f"{TR_IBAN} test ok") == "[IBAN] test ok"


def test_iban_with_bad_checksum_is_kept() -> None:
    bad = "TR34 0006 1005 1978 6457 8413 26"
    assert "[IBAN]" not in mask_text(bad)


def test_tckn() -> None:
    assert mask_text(f"TC kimlik no {TCKN}.") == "TC kimlik no [ID]."


@pytest.mark.parametrize("number", ["12345678901", "10000000147", "01234567890"])
def test_eleven_digits_failing_tckn_checksum_are_kept(number: str) -> None:
    assert mask_text(f"no {number}") == f"no {number}"


@pytest.mark.parametrize(
    "text",
    [
        "Order #123456 has not arrived",
        "Sipariş no SIP-2026-004512",
        "Tutar 1.250,00 TL, toplam 1 250 000 TL",
        "fiyat 1.234.567,89 TL",
        "Total $1,299.99",
        "Ticket 48213 and #4821345",
        "Error E-4012, code 0x80070005, HTTP 503",
        "Date 12.11.2026, 2026-11-12, 12/11/2026 14:30",
        "Firmware v2.3.14 build 20261112",
        "IP 192.168.100.200",
        "Serial SN-5321234567",
        "Tracking 5321234567",
        "price went up +12%",
        "ref 9.876.543.210",
        "Value 10000000146.5",
        "user@ is not an email",
    ],
)
def test_ordinary_numbers_are_not_masked(text: str) -> None:
    assert mask_text(text) == text


def test_mixed_turkish_message() -> None:
    text = (
        f"Merhaba, siparişim 4521 numaralı. Telefonum 0532 123 45 67, e-posta "
        f"musteri@ornek.com.tr. İade için IBAN {TR_IBAN}, TCKN {TCKN}. Kart: {VISA}. "
        f"Tutar 1.250,00 TL, tarih 12.11.2026."
    )
    assert mask_text(text) == (
        "Merhaba, siparişim 4521 numaralı. Telefonum [PHONE], e-posta "
        "[EMAIL]. İade için IBAN [IBAN], TCKN [ID]. Kart: [CARD]. "
        "Tutar 1.250,00 TL, tarih 12.11.2026."
    )


def test_mask_history_masks_all_text_and_keeps_the_rest() -> None:
    h = TicketHistory(
        ticket_id="1001",
        subject="Refund to ali@example.com",
        created_at=T0,
        comments=[
            Comment(
                id="c1",
                author_role=AuthorRole.CUSTOMER,
                body="Call 0532 123 45 67 about order 4521",
                created_at=T0,
                channel="email",
            )
        ],
        previous_tickets=[PreviousTicket(id="9", subject=f"IBAN {TR_IBAN}", created_at=T0)],
        transfers=[T0],
    )
    masked = mask_history(h)
    assert masked.subject == "Refund to [EMAIL]"
    assert masked.comments[0].body == "Call [PHONE] about order 4521"
    assert masked.comments[0].id == "c1"
    assert masked.comments[0].channel == "email"
    assert masked.previous_tickets[0].subject == "IBAN [IBAN]"
    assert masked.transfers == [T0]
    assert masked.ticket_id == "1001"
    # The original is untouched.
    assert h.subject == "Refund to ali@example.com"
