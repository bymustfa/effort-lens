"""Human corrections and the uncertain-ticket queue."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/corrections", tags=["corrections"])
