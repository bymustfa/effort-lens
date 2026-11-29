"""Evaluation runs: list, compare, start."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/eval", tags=["eval"])
