"""Replay stored decisions under a candidate config. Pure: no database, no I/O.

The scorer's inputs (signals and model labels) are kept in `decisions.result`.
Re-running `compute_score` and `decide_escalation` on them with another config
shows what that config would have done, without calling the model again.

Cooldown is replayed too: each ticket keeps a simulated "last alert", updated
whenever the simulated decision would have notified. Alerts sent before the
replayed window are not known here, so the first decision of a ticket always
starts without a cooldown.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from effortlens.config import AppConfig
from effortlens.core.models import LabelResult, LastNotification, ScoreResult
from effortlens.core.rules import decide_escalation
from effortlens.core.scoring import compute_score

STATUS_SCORED = "scored"


@dataclass(frozen=True)
class StoredDecision:
    """The parts of a `decisions` row the replay needs."""

    id: int
    ticket_id: str
    status: str
    created_at: datetime
    result: dict[str, Any] | None


@dataclass(frozen=True)
class Outcome:
    decision_id: int
    ticket_id: str
    created_at: datetime
    ces: float
    notify: bool
    channels: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class Replay:
    outcomes: dict[int, Outcome]
    skipped_unscored: int = 0
    skipped_no_result: int = 0


@dataclass(frozen=True)
class Change:
    before: Outcome
    after: Outcome

    @property
    def score_changed(self) -> bool:
        return self.before.ces != self.after.ces

    @property
    def newly_alerting(self) -> bool:
        return self.after.notify and not self.before.notify

    @property
    def no_longer_alerting(self) -> bool:
        return self.before.notify and not self.after.notify

    @property
    def channels_changed(self) -> bool:
        return (
            self.before.notify
            and self.after.notify
            and (set(self.before.channels) != set(self.after.channels))
        )


@dataclass(frozen=True)
class Comparison:
    changes: list[Change] = field(default_factory=list)
    evaluated: int = 0
    tickets_changed: int = 0
    score_changed: int = 0
    newly_alerting: int = 0
    no_longer_alerting: int = 0
    channels_changed: int = 0
    alerts_before: int = 0
    alerts_after: int = 0


def _rebuild(stored: StoredDecision) -> ScoreResult | None:
    if stored.result is None:
        return None
    try:
        return ScoreResult.model_validate(stored.result)
    except ValidationError:
        return None


def replay(decisions: Iterable[StoredDecision], config: AppConfig) -> Replay:
    """Score and escalate every decision again under `config`, oldest first per ticket."""
    ordered = sorted(decisions, key=lambda d: (d.created_at, d.id))
    last: dict[str, LastNotification] = {}
    outcomes: dict[int, Outcome] = {}
    unscored = 0
    no_result = 0
    for stored in ordered:
        if stored.status != STATUS_SCORED:
            unscored += 1
            continue
        original = _rebuild(stored)
        if original is None:
            no_result += 1
            continue
        label = LabelResult(
            labels=original.labels, model=original.model, prompt_version=original.prompt_version
        )
        result = compute_score(stored.ticket_id, original.signals, label, config)
        decision = decide_escalation(
            result, config.escalation, last.get(stored.ticket_id), stored.created_at
        )
        if decision.notify:
            last[stored.ticket_id] = LastNotification(sent_at=stored.created_at, score=result.ces)
        outcomes[stored.id] = Outcome(
            decision_id=stored.id,
            ticket_id=stored.ticket_id,
            created_at=stored.created_at,
            ces=result.ces,
            notify=decision.notify,
            channels=tuple(decision.channels),
            reason=decision.reason,
        )
    return Replay(outcomes, skipped_unscored=unscored, skipped_no_result=no_result)


def compare(before: Replay, after: Replay) -> Comparison:
    """What changed between two replays of the same decisions, newest first."""
    changes: list[Change] = []
    for decision_id, old in before.outcomes.items():
        new = after.outcomes.get(decision_id)
        if new is None:
            continue
        change = Change(old, new)
        if (
            change.score_changed
            or change.newly_alerting
            or change.no_longer_alerting
            or change.channels_changed
            or old.reason != new.reason
        ):
            changes.append(change)
    changes.sort(key=lambda c: (c.after.created_at, c.after.decision_id), reverse=True)
    return Comparison(
        changes=changes,
        evaluated=len(before.outcomes),
        tickets_changed=len({c.after.ticket_id for c in changes}),
        score_changed=sum(c.score_changed for c in changes),
        newly_alerting=sum(c.newly_alerting for c in changes),
        no_longer_alerting=sum(c.no_longer_alerting for c in changes),
        channels_changed=sum(c.channels_changed for c in changes),
        alerts_before=sum(len(o.channels) for o in before.outcomes.values() if o.notify),
        alerts_after=sum(len(o.channels) for o in after.outcomes.values() if o.notify),
    )


def alerts_by_channel(replayed: Replay) -> dict[str, int]:
    """How many alerts each channel would have received."""
    counts: Counter[str] = Counter()
    for outcome in replayed.outcomes.values():
        if outcome.notify:
            counts.update(outcome.channels)
    return dict(sorted(counts.items()))
