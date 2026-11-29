"""Scoring decisions: list, detail, CSV export, rescore."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/decisions", tags=["decisions"])
