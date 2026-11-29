"""Ticket history, fetched live from the source and masked."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/tickets", tags=["tickets"])
