"""Score one ticket: the work behind a single job."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from effortlens.config import AppConfig
from effortlens.core.errors import ConfigurationError, LLMInvalidOutput
from effortlens.core.models import Alert, LastNotification, Mode
from effortlens.core.pii import mask_history
from effortlens.core.ports import LLMClient, Notifier, TicketSource
from effortlens.core.rules import decide_escalation
from effortlens.core.scoring import compute_score
from effortlens.core.signals import extract_signals
from effortlens.db.models import Decision, DecisionStatus, Notification

MAX_ERROR_LENGTH = 500

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Deps:
    source: TicketSource
    llm: LLMClient
    notifier: Notifier
    config: AppConfig


def process_ticket(
    session: Session,
    deps: Deps,
    ticket_id: str,
    *,
    job_id: int | None = None,
    now: datetime | None = None,
) -> Decision:
    """Fetch, score and store one ticket; write back and notify as the mode allows.

    Does not commit. A RetryableError propagates, and the caller rolls back.
    """
    now = now or datetime.now(UTC)
    config = deps.config
    mode = config.mode

    # Jobs for the same ticket run one at a time, so two workers cannot both
    # pass the cooldown check and alert twice. Released at commit or rollback.
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext(ticket_id))))

    history = deps.source.fetch_history(ticket_id)
    masked = mask_history(history) if config.mask_pii else history
    signals = extract_signals(masked, now)

    try:
        label = deps.llm.label(masked)
    except LLMInvalidOutput as exc:
        decision = Decision(
            job_id=job_id,
            ticket_id=ticket_id,
            status=DecisionStatus.UNSCORED,
            mode=mode.value,
            model=config.llm.model,
            prompt_version=config.llm.prompt_version,
            error=(str(exc) or type(exc).__name__)[:MAX_ERROR_LENGTH],
            created_at=now,
        )
        session.add(decision)
        session.flush()
        return decision

    result = compute_score(ticket_id, signals, label, config)
    labels = result.labels
    decision = Decision(
        job_id=job_id,
        ticket_id=ticket_id,
        status=DecisionStatus.SCORED,
        mode=mode.value,
        ces=result.ces,
        uncertain=result.uncertain,
        category=labels.category.value,
        business_impact=labels.business_impact.value,
        confidence=labels.confidence,
        reason=labels.reason,
        result=result.model_dump(mode="json"),
        model=label.model,
        prompt_version=label.prompt_version,
        latency_ms=label.latency_ms,
        cost_usd=label.cost_usd,
        created_at=now,
    )
    session.add(decision)
    # The id is needed for alerts and notification rows.
    session.flush()

    if mode in (Mode.SHADOW, Mode.LIVE):
        deps.source.write_score(history, result)
        decision.written_to_source = True

    # Computed in every mode so dry-run and shadow show what would have happened.
    escalation = decide_escalation(
        result, config.escalation, _last_notification(session, ticket_id), now
    )
    decision.escalation_reason = escalation.reason

    if mode is Mode.LIVE and escalation.notify:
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
                # A channel the bot is not in must not cost the decision or the
                # alerts already posted to other channels. Retrying cannot help.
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
        if failed:
            decision.error = ("alert not sent: " + "; ".join(failed))[:MAX_ERROR_LENGTH]

    session.flush()
    return decision


def _last_notification(session: Session, ticket_id: str) -> LastNotification | None:
    row = session.scalars(
        select(Notification)
        .where(Notification.ticket_id == ticket_id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    return LastNotification(sent_at=row.created_at, score=row.score)
