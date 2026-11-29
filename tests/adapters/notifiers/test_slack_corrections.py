"""apply_correction and confirm_score against a real Postgres (skipped without one)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from effortlens.adapters.notifiers.corrections import (
    apply_correction,
    confirm_score,
    corrected_by_label,
)
from effortlens.core.errors import EffortLensError
from effortlens.db.models import Correction, Decision, DecisionStatus

pytestmark = pytest.mark.db


def _decision(session, ces: float | None = 5.8) -> Decision:  # type: ignore[no-untyped-def]
    decision = Decision(
        ticket_id="1001",
        mode="live",
        ces=ces,
        status=DecisionStatus.SCORED if ces is not None else DecisionStatus.UNSCORED,
    )
    session.add(decision)
    session.flush()
    return decision


def test_apply_correction_stores_row_and_writes_back(session, fake_source) -> None:  # type: ignore[no-untyped-def]
    decision = _decision(session)
    row = apply_correction(
        session, fake_source, decision_id=decision.id, new_score=3, corrected_by="ana (U1)"
    )
    session.commit()

    stored = session.scalars(select(Correction)).one()
    assert stored.id == row.id
    assert (stored.decision_id, stored.ticket_id) == (decision.id, "1001")
    assert (stored.old_score, stored.new_score) == (5.8, 3.0)
    assert (stored.corrected_by, stored.origin) == ("ana (U1)", "slack")
    assert fake_source.corrections == [
        {"ticket_id": "1001", "old_score": 5.8, "new_score": 3, "corrected_by": "ana (U1)"}
    ]


def test_old_score_is_latest_correction(session) -> None:  # type: ignore[no-untyped-def]
    decision = _decision(session)
    apply_correction(session, None, decision_id=decision.id, new_score=3, corrected_by="a")
    second = apply_correction(
        session, None, decision_id=decision.id, new_score=4, corrected_by="b", origin="zendesk"
    )
    assert (second.old_score, second.new_score, second.origin) == (3.0, 4.0, "zendesk")


def test_confirm_records_same_score_without_source(session, fake_source) -> None:  # type: ignore[no-untyped-def]
    decision = _decision(session)
    row = confirm_score(session, decision_id=decision.id, corrected_by="ana")
    assert (row.old_score, row.new_score) == (5.8, 5.8)
    assert fake_source.corrections == []
    apply_correction(session, None, decision_id=decision.id, new_score=2, corrected_by="b")
    assert confirm_score(session, decision_id=decision.id, corrected_by="c").new_score == 2.0


def test_unknown_decision(session, fake_source) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(EffortLensError, match="Unknown decision 999"):
        apply_correction(session, fake_source, decision_id=999, new_score=3, corrected_by="a")
    with pytest.raises(EffortLensError, match="Unknown decision 999"):
        confirm_score(session, decision_id=999, corrected_by="a")
    assert fake_source.corrections == []


@pytest.mark.parametrize("score", [0.5, 7.5, float("nan")])
def test_score_out_of_range(session, score) -> None:  # type: ignore[no-untyped-def]
    decision = _decision(session)
    with pytest.raises(EffortLensError, match="between 1 and 7"):
        apply_correction(session, None, decision_id=decision.id, new_score=score, corrected_by="a")


def test_unscored_decision_cannot_be_corrected(session) -> None:  # type: ignore[no-untyped-def]
    decision = _decision(session, ces=None)
    with pytest.raises(EffortLensError, match="no score"):
        apply_correction(session, None, decision_id=decision.id, new_score=3, corrected_by="a")


def test_does_not_commit(session_factory) -> None:  # type: ignore[no-untyped-def]
    with session_factory() as s:
        decision = _decision(s)
        s.commit()
        apply_correction(s, None, decision_id=decision.id, new_score=3, corrected_by="a")
        s.rollback()
    with session_factory() as s:
        assert s.scalars(select(Correction)).all() == []


def test_corrected_by_label() -> None:
    assert corrected_by_label("Ana", "U1") == "Ana (U1)"
    assert corrected_by_label(None, "U1") == "U1"
    assert corrected_by_label("", "U1") == "U1"
