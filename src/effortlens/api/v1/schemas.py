"""Response and request models shared by more than one /api/v1 router.

Router-specific models live in the router's own module. The OpenAPI schema,
and from it the web UI's TypeScript types, is generated from these.
"""

from __future__ import annotations

from pydantic import BaseModel


class Page[T](BaseModel):
    """One page of a keyset-paginated list. `next_cursor` is None on the last page."""

    items: list[T]
    next_cursor: str | None = None
