"""Store a human correction of a score and write it back to the ticket.

These functions never commit: the caller owns the transaction.
"""

from __future__ import annotations

import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from effortlens.core.errors import EffortLensError
from effortlens.core.ports import TicketSource
from effortlens.db.models import Correction, Decision

MIN_SCORE = 1.0
MAX_SCORE = 7.0


def corrected_by_label(name: str | None, slack_user_id: str) -> str:
    """The corrected_by value everywhere: "name (Uxxx)", or the bare id without a name."""
    return f"{name} ({slack_user_id})" if name else slack_user_id


def _current_score(session: Session, decision_id: int) -> tuple[Decision, float]:
    """The decision and its score as it stands now, after earlier corrections."""
    decision = session.get(Decision, decision_id)
    if decision is None:
        raise EffortLensError(f"Unknown decision {decision_id}")
    latest = session.scalar(
        select(Correction.new_score)
        .where(Correction.decision_id == decision_id)
        .order_by(Correction.id.desc())
        .limit(1)
    )
    if latest is not None:
        return decision, latest
    if decision.ces is None:
        raise EffortLensError(f"Decision {decision_id} has no score to correct")
    return decision, decision.ces


def _record(
    session: Session,
    decision: Decision,
    *,
    old_score: float,
    new_score: float,
    corrected_by: str,
    origin: str,
    note: str | None,
) -> Correction:
    correction = Correction(
        decision_id=decision.id,
        ticket_id=decision.ticket_id,
        old_score=old_score,
        new_score=new_score,
        corrected_by=corrected_by[:128],
        origin=origin,
        note=note or None,
    )
    session.add(correction)
    # Surface database errors before anything is written to the ticket source.
    session.flush()
    return correction


def apply_correction(
    session: Session,
    source: TicketSource | None,
    *,
    decision_id: int,
    new_score: float,
    corrected_by: str,
    origin: str = "slack",
    note: str | None = None,
) -> Correction:
    if not (math.isfinite(new_score) and MIN_SCORE <= new_score <= MAX_SCORE):
        raise EffortLensError(f"A score must be between 1 and 7, got {new_score}")
    decision, old_score = _current_score(session, decision_id)
    correction = _record(
        session,
        decision,
        old_score=old_score,
        new_score=new_score,
        corrected_by=corrected_by,
        origin=origin,
        note=note,
    )
    if source is not None:
        source.write_correction(
            decision.ticket_id,
            old_score=old_score,
            new_score=new_score,
            corrected_by=corrected_by,
        )
    return correction


def confirm_score(
    session: Session,
    *,
    decision_id: int,
    corrected_by: str,
    origin: str = "slack",
    note: str | None = None,
) -> Correction:
    """Record that a human agreed with the current score.

    Stored as a correction with new_score == old_score: agreement is
    evaluation data too. Nothing is written to the ticket source.
    """
    decision, score = _current_score(session, decision_id)
    return _record(
        session,
        decision,
        old_score=score,
        new_score=score,
        corrected_by=corrected_by,
        origin=origin,
        note=note,
    )
