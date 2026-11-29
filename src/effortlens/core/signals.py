"""Layer A: structural signals counted from the ticket history.

Everything here is deterministic. No model is involved.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

from effortlens.core.models import AuthorRole, Comment, Signals, TicketHistory

REPEAT_WINDOW = timedelta(days=30)
REPEAT_SIMILARITY = 0.5
_CLOSED_STATUSES = frozenset({"solved", "closed"})

_REPLY_PREFIX = re.compile(r"^\s*(?:(?:re|fwd|fw)\s*:\s*)+")
_NON_WORD = re.compile(r"[\W_]+")
_MIN_TOKEN_LEN = 3


def extract_signals(history: TicketHistory, now: datetime) -> Signals:
    customer = [c for c in history.comments if _is_customer(c)]
    channels = {c.channel for c in customer if c.channel is not None}
    return Signals(
        customer_message_count=len(customer),
        transfer_count=len(history.transfers),
        repeat_topic_30d=_has_repeat_topic(history),
        reopened=bool(history.reopens),
        channel_switch=len(channels) > 1,
        max_wait_hours=_max_wait_hours(history, now),
    )


def subject_similarity(a: str, b: str) -> float:
    """Jaccard similarity of the normalized token sets of two subjects."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _is_customer(c: Comment) -> bool:
    return c.public and c.author_role is AuthorRole.CUSTOMER


def _is_agent_reply(c: Comment) -> bool:
    return c.public and c.author_role is AuthorRole.AGENT


def _max_wait_hours(history: TicketHistory, now: datetime) -> float:
    longest = timedelta(0)
    waiting_since: datetime | None = None
    for c in history.comments:
        if _is_customer(c) and waiting_since is None:
            waiting_since = c.created_at
        elif _is_agent_reply(c) and waiting_since is not None:
            longest = max(longest, c.created_at - waiting_since)
            waiting_since = None
    if waiting_since is not None:
        closed = history.status.lower() in _CLOSED_STATUSES
        end = history.comments[-1].created_at if closed else now
        longest = max(longest, end - waiting_since)
    return longest.total_seconds() / 3600


def _has_repeat_topic(history: TicketHistory) -> bool:
    for prev in history.previous_tickets:
        if prev.id == history.ticket_id:
            continue
        age = history.created_at - prev.created_at
        if timedelta(0) <= age <= REPEAT_WINDOW and (
            subject_similarity(prev.subject, history.subject) >= REPEAT_SIMILARITY
        ):
            return True
    return False


def _fold(text: str) -> str:
    # casefold() turns Turkish "İ" into "i" + U+0307, which would split words on
    # the combining mark. Stripping marks also lets "odeme" match "ödeme", which
    # customers typing without Turkish keyboards produce all the time.
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.replace("ı", "i")


def _tokens(subject: str) -> set[str]:
    text = _REPLY_PREFIX.sub("", _fold(subject))
    return {t for t in _NON_WORD.split(text) if len(t) >= _MIN_TOKEN_LEN}
