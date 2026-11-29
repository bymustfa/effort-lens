"""Mask personal data before ticket text leaves the process (e.g. to a model).

Regex candidates are validated (Luhn, IBAN mod-97, TCKN checksum, digit
counts) so that order numbers, amounts, ticket ids, error codes and dates
stay readable.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from effortlens.core.models import TicketHistory

EMAIL = "[EMAIL]"
PHONE = "[PHONE]"
CARD = "[CARD]"
IBAN = "[IBAN]"
ID = "[ID]"

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# Compact, or printed in groups of four. Group matches may swallow a following
# word; _mask_prefix trims those off again.
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[A-Z0-9]{11,30}|(?: [A-Z0-9]{1,4}){3,8})\b")

# Lengths per country. A known country must match its length exactly, which also
# keeps _mask_prefix from accepting a shorter run that happens to pass mod-97.
_IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22,
    "CH": 21, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "EE": 20, "ES": 24, "FI": 18,
    "FR": 27, "GB": 22, "GE": 22, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IL": 23,
    "IS": 26, "IT": 27, "KW": 30, "KZ": 20, "LB": 28, "LI": 21, "LT": 20, "LU": 20,
    "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MT": 31, "NL": 18, "NO": 15,
    "PL": 28, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SE": 24, "SI": 19,
    "SK": 24, "SM": 27, "TN": 24, "TR": 26, "UA": 29,
}  # fmt: skip

_CARD_RE = re.compile(r"(?<![\d.,])\d(?:[ -]?\d){12,18}(?![\d])")

_TCKN_RE = re.compile(r"(?<![\w.,/-])[1-9]\d{10}(?![\w/-]|[.,]\d)")

_SEP = r"[ .-]?"
# +90 532 123 45 67, +44 20 7946 0958, 0090 (532) 123-45-67 ...
_INTL_PHONE_RE = re.compile(r"(?<![\w+])(?:\+\d|0090)[\d ().-]{6,22}\d")
# 0532 123 45 67, 0 (532) 123 45 67, (0532) 123 45 67, 0212-123-45-67, 05321234567
_TR_PHONE_RE = re.compile(
    rf"(?<![\w.,/-])(?:\(0{_SEP}|0{_SEP}\(?)[2-5]\d{{2}}\)?"
    rf"{_SEP}\d{{3}}{_SEP}\d{{2}}{_SEP}\d{{2}}(?![\w/-]|[.,]\d)"
)
# 532 123 45 67 / (532) 123 45 67: without the leading 0, separators are required
# so that plain ten-digit numbers are left alone.
_TR_MOBILE_RE = re.compile(
    r"(?<![\w.,/-])\(?5\d{2}\)?[ .-]\d{3}[ .-]\d{2}[ .-]\d{2}(?![\w/-]|[.,]\d)"
)


def mask_text(text: str) -> str:
    text = _EMAIL_RE.sub(EMAIL, text)
    text = _IBAN_RE.sub(lambda m: _mask_prefix(m.group(), _is_iban, IBAN, " "), text)
    text = _CARD_RE.sub(lambda m: _mask_prefix(m.group(), _is_card, CARD, " "), text)
    text = _TCKN_RE.sub(lambda m: ID if _is_tckn(m.group()) else m.group(), text)
    text = _INTL_PHONE_RE.sub(lambda m: _mask_prefix(m.group(), _is_intl_phone, PHONE, " "), text)
    text = _TR_PHONE_RE.sub(PHONE, text)
    return _TR_MOBILE_RE.sub(PHONE, text)


def mask_history(history: TicketHistory) -> TicketHistory:
    return history.model_copy(
        update={
            "subject": mask_text(history.subject),
            "comments": [
                c.model_copy(update={"body": mask_text(c.body)}) for c in history.comments
            ],
            "previous_tickets": [
                p.model_copy(update={"subject": mask_text(p.subject)})
                for p in history.previous_tickets
            ],
        }
    )


def _mask_prefix(candidate: str, valid: Callable[[str], bool], placeholder: str, sep: str) -> str:
    """Mask the longest run of leading `sep`-separated parts that is valid.

    A greedy candidate can run into the next number or word; the parts after
    the valid prefix are kept as they were.
    """
    parts = candidate.split(sep)
    for k in range(len(parts), 0, -1):
        head = sep.join(parts[:k])
        if valid(head):
            rest = sep.join(parts[k:])
            return f"{placeholder}{sep}{rest}" if rest else placeholder
    return candidate


def _digits(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())


def _is_card(s: str) -> bool:
    if re.search(r"[ -]{2}", s) or s[-1] in " -":
        return False
    digits = _digits(s)
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _is_iban(s: str) -> bool:
    compact = s.replace(" ", "")
    expected = _IBAN_LENGTHS.get(compact[:2])
    if expected is not None and len(compact) != expected:
        return False
    if not 15 <= len(compact) <= 34 or not compact[2:4].isdigit():
        return False
    rearranged = compact[4:] + compact[:4]
    numeric = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(numeric) % 97 == 1


def _is_tckn(s: str) -> bool:
    d = [int(ch) for ch in s]
    if len(d) != 11 or d[0] == 0:
        return False
    odd = d[0] + d[2] + d[4] + d[6] + d[8]
    even = d[1] + d[3] + d[5] + d[7]
    return (odd * 7 - even) % 10 == d[9] and sum(d[:10]) % 10 == d[10]


def _is_intl_phone(s: str) -> bool:
    if s[-1] in " ().-":
        return False
    digits = _digits(s)
    if s.startswith("0090"):
        digits = digits[2:]
    return 9 <= len(digits) <= 15
