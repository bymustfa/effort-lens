"""Response and request models shared by more than one /api/v1 router.

Router-specific models live in the router's own module. The OpenAPI schema,
and from it the web UI's TypeScript types, is generated from these.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Page[T](BaseModel):
    """One page of a keyset-paginated list. `next_cursor` is None on the last page."""

    items: list[T]
    next_cursor: str | None = None


class DecisionSummary(BaseModel):
    """One decision as lists show it. Never includes ticket text."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: str
    status: str
    mode: str
    ces: float | None
    uncertain: bool
    category: str | None
    business_impact: str | None
    confidence: float | None
    reason: str | None
    model: str | None
    prompt_version: str | None
    cost_usd: float | None
    escalation_reason: str | None
    written_to_source: bool
    created_at: datetime
