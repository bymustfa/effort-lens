"""Runtime settings (mode, weights, escalation), history and simulation."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/settings", tags=["settings"])
