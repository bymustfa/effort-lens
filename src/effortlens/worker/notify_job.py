"""Send the alert for an existing decision (job kind "notify").

Queued when a lead resolves an uncertain ticket as high effort in the web
UI. payload: {"decision_id": int, "requested_by": str}. Sends only in live
mode, through the same routing and cooldown rules as the score pipeline.
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import func, select

from effortlens.core.errors import ConfigurationError
from effortlens.core.models import Alert, Mode, ScoreResult
from effortlens.core.pii import mask_history
from effortlens.core.rules import decide_escalation
from effortlens.db.models import Correction, Decision, Notification
from effortlens.db.session import SessionFactory, session_scope
from effortlens.settings_store import effective_config
from effortlens.worker.pipeline import Deps, _last_notification
from effortlens.worker.queue import ClaimedJob

logger = logging.getLogger(__name__)


def run_notify_job(
    session_factory: SessionFactory, deps: Deps, job: ClaimedJob, now: datetime
) -> str | None:
    payload = job.payload or {}
    decision_id = payload.get("decision_id")
    if not isinstance(decision_id, int):
        raise ConfigurationError(f"Notify job {job.id} has no decision_id")

    with session_scope(session_factory) as session:
        config = effective_config(session, deps.config)
        if config.mode is not Mode.LIVE:
            return f"skipped: mode is {config.mode.value}"

        decision = session.get(Decision, decision_id)
        if decision is None or decision.result is None:
            raise ConfigurationError(f"Decision {decision_id} has no score to alert on")
        ticket_id = decision.ticket_id
        # Same guard as the pipeline: one alert decision per ticket at a time.
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext(ticket_id))))

        # The human's word replaces the model's: the score they set, and no
        # longer uncertain (they just settled that).
        result = ScoreResult.model_validate(decision.result)
        corrected = session.scalar(
            select(Correction.new_score)
            .where(Correction.decision_id == decision_id)
            .order_by(Correction.id.desc())
            .limit(1)
        )
        result = result.model_copy(
            update={"uncertain": False, "ces": corrected if corrected is not None else result.ces}
        )

        escalation = decide_escalation(
            result, config.escalation, _last_notification(session, ticket_id), now
        )
        if not escalation.notify:
            return f"skipped: {escalation.reason}"

        history = deps.source.fetch_history(ticket_id)
        masked = mask_history(history) if config.mask_pii else history
        sent = 0
        failed: list[str] = []
        for channel in escalation.channels:
            try:
                ref = deps.notifier.notify(
                    Alert(
                        decision_id=decision.id,
                        channel=channel,
                        subject=masked.subject,
                        ticket_url=history.url,
                        result=result,
                        reason=escalation.reason,
                    )
                )
            except ConfigurationError as exc:
                logger.warning(
                    "alert not sent",
                    extra={"ticket_id": ticket_id, "channel": channel, "error": str(exc)},
                )
                failed.append(f"{channel}: {exc}")
                continue
            session.add(
                Notification(
                    decision_id=decision.id,
                    ticket_id=ticket_id,
                    channel=channel,
                    message_ref=ref,
                    score=result.ces,
                    reason=escalation.reason,
                    created_at=now,
                )
            )
            sent += 1
        if not sent:
            raise ConfigurationError("alert not sent: " + "; ".join(failed))
        session.flush()
        suffix = f" ({len(failed)} failed)" if failed else ""
        return f"sent to {sent} channel(s){suffix}"
