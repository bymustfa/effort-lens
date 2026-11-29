"""Keyset pagination on (created_at, id), newest first.

The cursor is opaque to clients: base64 of the last row's sort key.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Select, and_, or_
from sqlalchemy.orm import InstrumentedAttribute

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
# Row ids are 32-bit integers; a larger one in a forged cursor would be a database error.
MAX_ROW_ID = 2**31 - 1


def encode_cursor(created_at: datetime, row_id: int) -> str:
    raw = json.dumps([created_at.isoformat(), row_id]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        created, row_id = json.loads(base64.urlsafe_b64decode(padded))
        row = int(row_id)
        if not 0 <= row <= MAX_ROW_ID:
            raise ValueError("row id out of range")
        return datetime.fromisoformat(created), row
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "Invalid cursor") from exc


def paginate(
    stmt: Select[Any],
    created_at: InstrumentedAttribute[datetime],
    row_id: InstrumentedAttribute[int],
    cursor: str | None,
    limit: int,
) -> Select[Any]:
    """Order newest first, start after `cursor`, fetch limit + 1 to detect a next page."""
    if cursor is not None:
        at, last = decode_cursor(cursor)
        stmt = stmt.where(or_(created_at < at, and_(created_at == at, row_id < last)))
    return stmt.order_by(created_at.desc(), row_id.desc()).limit(limit + 1)


def page_of[T](rows: list[T], limit: int, key: Any) -> tuple[list[T], str | None]:
    """Split limit + 1 rows into the page and the next cursor; key(row) -> (created_at, id)."""
    if len(rows) <= limit:
        return rows, None
    rows = rows[:limit]
    return rows, encode_cursor(*key(rows[-1]))
