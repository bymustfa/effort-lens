"""Send the alert for an existing decision (job kind "notify").

Queued when a lead resolves an uncertain ticket as high effort in the web
UI. payload: {"decision_id": int, "requested_by": str}. Sends only in live
mode, through the same routing and cooldown rules as the score pipeline.
"""

from __future__ import annotations

from datetime import datetime

from effortlens.core.errors import ConfigurationError
from effortlens.db.session import SessionFactory
from effortlens.worker.pipeline import Deps
from effortlens.worker.queue import ClaimedJob


def run_notify_job(
    session_factory: SessionFactory, deps: Deps, job: ClaimedJob, now: datetime
) -> str | None:
    raise ConfigurationError("Notify jobs are not implemented yet")
