"""The web UI's JSON API, mounted at /api/v1.

Every route here needs the CSRF header on writes (see `api.auth`). Each
router checks roles itself with `require_role`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from effortlens.api import auth
from effortlens.api.v1 import (
    corrections,
    decisions,
    eval,
    integrations,
    jobs,
    labeling,
    notifications,
    playground,
    settings,
    stats,
    tickets,
    users,
)

AREAS = (
    stats,
    decisions,
    tickets,
    corrections,
    users,
    settings,
    labeling,
    eval,
    jobs,
    notifications,
    integrations,
    playground,
)

router = APIRouter(prefix="/api/v1", dependencies=[Depends(auth.require_csrf)])
router.include_router(auth.router)
for _area in AREAS:
    router.include_router(_area.router)
