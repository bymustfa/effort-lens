"""Score a pasted conversation without saving anything."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/playground", tags=["playground"])
