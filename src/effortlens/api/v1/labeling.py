"""Gold labels for evaluation."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/labeling", tags=["labeling"])
