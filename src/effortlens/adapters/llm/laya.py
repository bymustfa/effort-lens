"""Experimental labeler on Laya, a local non-autoregressive decision engine.

Laya answers typed questions (choice, score, yes/no) in one forward pass and
returns calibrated probabilities, a conformal prediction set, an abstain flag
and a route ("auto" or "review"). It cannot write text, so the `reason` field
is a templated sentence built from the answers.

laya is an optional extra (`pip install effortlens[laya]`). It is imported on
first use, so importing this module never needs it.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from importlib import metadata
from pathlib import Path
from typing import Any

from effortlens.core.errors import EffortLensError, LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import (
    AuthorRole,
    BusinessImpact,
    Category,
    LabelResult,
    LLMLabels,
    TicketHistory,
)

PROMPT_VERSION = "laya-q1"

# A ticket whose category or impact answer is not trusted gets at most this
# confidence, so it lands below the usual uncertainty floor (0.6) downstream.
UNTRUSTED_CONFIDENCE_CAP = 0.59

# Laya reads up to ~73k tokens; keep the state well under that.
MAX_STATE_CHARS = 24_000

FRUSTRATION_ANCHORS = [
    "calm: neutral or friendly, no annoyance",
    "mildly annoyed: some impatience or disappointment",
    "frustrated: clear complaints, raised tone, mentions wasted time",
    "very frustrated: angry, threatens to cancel, escalate or leave",
]

QUESTIONS: dict[str, dict[str, Any]] = {
    "category": {
        "type": "choice",
        "instructions": "What is this support ticket mainly about?",
        "criteria": {
            Category.BILLING.value: "invoices, charges, refunds, payments, plans and pricing",
            Category.HARDWARE.value: "physical devices: card readers, printers, terminals, cables",
            Category.ONBOARDING.value: "setting up a new account, first configuration, first steps",
            Category.SOFTWARE.value: "app or website bugs, errors, crashes, login, integrations",
            Category.OTHER.value: "anything that fits none of the other options",
        },
    },
    "business_impact": {
        "type": "choice",
        "instructions": (
            "What can the customer not do because of this problem? Judge the effect on their "
            "work, not their tone."
        ),
        "criteria": {
            BusinessImpact.NONE.value: "nothing is stopped: a question, a request or a minor issue",
            BusinessImpact.DEGRADED.value: (
                "work goes on but slower or with a workaround, or only part of it is affected"
            ),
            BusinessImpact.BLOCKED.value: (
                "the customer cannot take payments, sell, log in or do their core work at all"
            ),
        },
    },
    "frustration": {
        "type": "score",
        "instructions": "How frustrated is the customer in their own messages?",
        "criteria": FRUSTRATION_ANCHORS,
    },
    "customer_repeating_info": {
        "type": "noul",
        "instructions": (
            "Does the customer have to repeat information they already gave earlier in this "
            "ticket, such as an order number, a serial number or the steps they already tried?"
        ),
    },
}


class LayaNotInstalled(EffortLensError, ImportError):
    """laya is missing. It is not retryable: install the extra."""


class LayaLLM:
    """LLMClient backed by a local Laya agent. Experimental."""

    def __init__(
        self, *, calibration_dir: str | Path | None = None, agent: Any | None = None
    ) -> None:
        self._calibration_dir = Path(calibration_dir) if calibration_dir is not None else None
        self._agent = agent
        self._calibration_loaded = False
        self._model: str | None = None
        self.last_fit_report: Any = None

    # -- LLMClient ---------------------------------------------------------

    def label(self, history: TicketHistory) -> LabelResult:
        agent = self._get_agent()
        state = render_state(history)
        start = time.perf_counter()
        try:
            out = agent.predict(state, QUESTIONS)
        except Exception as exc:
            raise _engine_error(exc) from exc
        latency_ms = int((time.perf_counter() - start) * 1000)
        labels = parse_answers(out)
        return LabelResult(
            labels=labels,
            model=self._model_name(),
            prompt_version=PROMPT_VERSION,
            latency_ms=latency_ms,
            input_tokens=None,
            output_tokens=None,
            cost_usd=0.0,
        )

    # -- calibration -------------------------------------------------------

    def fit(self, rows: list[tuple[TicketHistory, LLMLabels]]) -> None:
        """Fit Laya's heads and calibration on labelled tickets.

        Few rows can make every answer route to "review"; see docs/laya.md.
        """
        agent = self._get_agent()
        min_rows = _min_rows()
        if min_rows is not None and len(rows) < min_rows:
            raise ValueError(f"Laya needs at least {min_rows} labelled tickets, got {len(rows)}")
        data = [
            {
                "state": render_state(history),
                "gold": {
                    "category": labels.category.value,
                    "business_impact": labels.business_impact.value,
                    "frustration": labels.frustration,
                    "customer_repeating_info": labels.customer_repeating_info,
                },
            }
            for history, labels in rows
        ]
        try:
            self.last_fit_report = agent.fit(data, questions=QUESTIONS)
        except Exception as exc:
            raise _engine_error(exc) from exc

    def save_calibration(self, directory: str | Path) -> None:
        self._get_agent().save_calibration(str(directory))

    # -- internals ---------------------------------------------------------

    def _get_agent(self) -> Any:
        if self._agent is None:
            laya = _import_laya()
            try:
                self._agent = laya.Agent()
            except (ConnectionError, TimeoutError, OSError) as exc:
                # Usually the first-run model download.
                raise LLMUnavailable(f"could not load the Laya model: {exc}") from exc
        if self._calibration_dir is not None and not self._calibration_loaded:
            self._agent.load_calibration(str(self._calibration_dir))
            self._calibration_loaded = True
        return self._agent

    def _model_name(self) -> str:
        if self._model is None:
            try:
                self._model = f"laya-{metadata.version('laya')}"
            except metadata.PackageNotFoundError:
                self._model = "laya"
        return self._model


def _import_laya() -> Any:
    try:
        import laya
    except ImportError as exc:
        raise LayaNotInstalled(
            "The Laya labeler needs the optional extra: pip install 'effortlens[laya]'"
        ) from exc
    return laya


def _min_rows() -> int | None:
    laya = _import_laya()
    vega_agent = getattr(laya, "VegaAgent", None)
    if vega_agent is None or not hasattr(vega_agent, "min_rows"):
        return None
    return int(vega_agent.min_rows(QUESTIONS))


def _engine_error(exc: Exception) -> EffortLensError:
    if isinstance(exc, EffortLensError):
        return exc
    transient = isinstance(exc, ConnectionError | TimeoutError | MemoryError) or (
        isinstance(exc, RuntimeError) and "out of memory" in str(exc).lower()
    )
    if transient:
        return LLMUnavailable(f"Laya engine failed: {exc}")
    return LLMInvalidOutput(f"Laya engine failed: {type(exc).__name__}: {exc}")


# -- rendering -------------------------------------------------------------


def render_state(history: TicketHistory) -> str:
    """Plain-text ticket for Laya: subject, then every message oldest first."""
    head = f"Subject: {history.subject}\n"
    lines = []
    for c in history.comments:
        role = {AuthorRole.CUSTOMER: "Customer", AuthorRole.AGENT: "Agent"}.get(
            c.author_role, "System"
        )
        note = "" if c.public else " (internal note)"
        lines.append(f"[{role}{note}] {c.body.strip()}")
    body = "\n\n".join(lines)
    if len(head) + len(body) > MAX_STATE_CHARS:
        # Keep the most recent messages.
        body = "[earlier messages cut]\n" + body[-(MAX_STATE_CHARS - len(head) - 25) :]
    return head + "\n" + body


# -- parsing ---------------------------------------------------------------


def parse_answers(out: Any) -> LLMLabels:
    """Turn Laya's predict() output into LLMLabels, or raise LLMInvalidOutput."""
    try:
        answers = out["answers"]
        category = Category(_choice(answers["category"]))
        impact = BusinessImpact(_choice(answers["business_impact"]))
        frustration = _score(answers["frustration"], len(FRUSTRATION_ANCHORS))
        repeating_p = _noul(answers["customer_repeating_info"])
        p_category = _top_probability(answers["category"])
        p_impact = _top_probability(answers["business_impact"])
        trusted = _trusted(answers["category"]) and _trusted(answers["business_impact"])
    except (KeyError, TypeError, ValueError) as exc:
        raise LLMInvalidOutput(f"unexpected Laya output: {type(exc).__name__}: {exc}") from exc

    confidence = min(p_category, p_impact)
    if not trusted:
        confidence = min(confidence, UNTRUSTED_CONFIDENCE_CAP)
    reason = (
        f"[templated] Laya: {category.value}, {impact.value} "
        f"(p={p_category:.2f}/{p_impact:.2f}); frustration {frustration}/3; "
        f"repeating info p={repeating_p:.2f}" + ("" if trusted else "; routed to review") + "."
    )
    return LLMLabels(
        category=category,
        business_impact=impact,
        frustration=frustration,
        customer_repeating_info=repeating_p >= 0.5,
        confidence=round(confidence, 4),
        reason=reason,
    )


def _choice(answer: Mapping[str, Any]) -> str:
    choice = answer["choice"]
    if not isinstance(choice, str):
        raise TypeError(f"choice is {type(choice).__name__}, expected str")
    return choice


def _score(answer: Mapping[str, Any], levels: int) -> int:
    value = answer["score"]
    if isinstance(value, str) and value in FRUSTRATION_ANCHORS:
        index = FRUSTRATION_ANCHORS.index(value)
    elif isinstance(value, bool):
        raise TypeError("score is a bool")
    else:
        index = round(float(value))
    if not 0 <= index < levels:
        raise ValueError(f"score {value!r} is outside 0..{levels - 1}")
    return index


def _noul(answer: Mapping[str, Any]) -> float:
    return _probability(answer["noul"])


def _top_probability(answer: Mapping[str, Any]) -> float:
    if answer.get("answer_confidence") is not None:
        return _probability(answer["answer_confidence"])
    probabilities = answer["probabilities"]
    return _probability(probabilities[answer["choice"]])


def _probability(value: Any) -> float:
    if isinstance(value, bool):
        raise TypeError("probability is a bool")
    p = float(value)
    if not 0.0 <= p <= 1.0:
        raise ValueError(f"probability {p} is outside 0..1")
    return p


def _trusted(answer: Mapping[str, Any]) -> bool:
    return (
        not answer.get("abstain", False)
        and not answer.get("unbound", False)
        and answer.get("route", "auto") == "auto"
    )
