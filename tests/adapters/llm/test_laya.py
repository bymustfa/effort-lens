"""LayaLLM with a fake agent. laya itself is never imported here."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

import pytest

from effortlens.adapters.llm import laya as laya_adapter
from effortlens.adapters.llm.laya import (
    QUESTIONS,
    UNTRUSTED_CONFIDENCE_CAP,
    LayaLLM,
    LayaNotInstalled,
    render_state,
)
from effortlens.core.errors import LLMInvalidOutput, LLMUnavailable
from effortlens.core.models import (
    BusinessImpact,
    Category,
    LLMLabels,
    TicketHistory,
)


def _choice(choice: str, p: float, *, route: str = "auto", **extra: Any) -> dict[str, Any]:
    return {
        "choice": choice,
        "probabilities": {choice: p},
        "answer_confidence": p,
        "prediction_set": [choice],
        "abstain": False,
        "unbound": False,
        "route": route,
        **extra,
    }


def _output(**overrides: Any) -> dict[str, Any]:
    answers: dict[str, Any] = {
        "category": _choice("hardware", 0.9),
        "business_impact": _choice("blocked", 0.8),
        "frustration": {"score": 2, "route": "auto"},
        "customer_repeating_info": {"noul": 0.7, "route": "auto"},
    }
    answers.update(overrides)
    return {"answers": answers}


class FakeAgent:
    def __init__(self, out: Any = None, exc: Exception | None = None) -> None:
        self.out = out if out is not None else _output()
        self.exc = exc
        self.calls: list[tuple[str, Any]] = []
        self.fit_calls: list[tuple[list[dict[str, Any]], Any]] = []
        self.saved: list[str] = []
        self.loaded: list[str] = []

    def predict(self, state: str, questions: Any) -> Any:
        self.calls.append((state, questions))
        if self.exc is not None:
            raise self.exc
        return self.out

    def fit(self, rows: list[dict[str, Any]], *, questions: Any) -> dict[str, Any]:
        self.fit_calls.append((rows, questions))
        return {"n_fit": len(rows)}

    def save_calibration(self, directory: str) -> None:
        self.saved.append(directory)

    def load_calibration(self, directory: str) -> None:
        self.loaded.append(directory)


class FakeLayaModule:
    """Stands in for `import laya`."""

    def __init__(self, agent: FakeAgent, min_rows: int = 2) -> None:
        self._agent = agent
        rows = min_rows

        class VegaAgent:
            @staticmethod
            def min_rows(questions: Any) -> int:
                return rows

        self.VegaAgent = VegaAgent

    def Agent(self) -> FakeAgent:  # noqa: N802 - mirrors laya.Agent
        return self._agent


@pytest.fixture
def history(make_history: Callable[..., TicketHistory]) -> TicketHistory:
    return make_history(
        [
            ("customer", "The reader will not pair."),
            ("agent", "Please restart it."),
            ("customer", "I already restarted it twice, as I said."),
        ]
    )


def test_label_maps_answers(history: TicketHistory) -> None:
    agent = FakeAgent()
    result = LayaLLM(agent=agent).label(history)

    labels = result.labels
    assert labels.category is Category.HARDWARE
    assert labels.business_impact is BusinessImpact.BLOCKED
    assert labels.frustration == 2
    assert labels.customer_repeating_info is True
    assert labels.confidence == pytest.approx(0.8)
    assert labels.reason.startswith("[templated] Laya: hardware, blocked")
    assert result.prompt_version == "laya-q1"
    assert result.model.startswith("laya")
    assert result.cost_usd == 0.0
    assert result.input_tokens is None and result.output_tokens is None
    assert result.latency_ms >= 0

    state, questions = agent.calls[0]
    assert questions is QUESTIONS
    assert "Subject: Card reader keeps disconnecting" in state
    assert "[Customer] I already restarted it twice" in state


def test_questions_cover_every_label_option() -> None:
    assert set(QUESTIONS["category"]["criteria"]) == {c.value for c in Category}
    assert set(QUESTIONS["business_impact"]["criteria"]) == {b.value for b in BusinessImpact}
    assert len(QUESTIONS["frustration"]["criteria"]) == 4
    assert QUESTIONS["customer_repeating_info"]["type"] == "noul"


@pytest.mark.parametrize(
    "override",
    [
        {"category": _choice("hardware", 0.95, abstain=True)},
        {"business_impact": _choice("blocked", 0.95, route="review")},
        {"category": _choice("hardware", 0.95, unbound=True)},
    ],
)
def test_untrusted_answers_cap_confidence(history: TicketHistory, override: Any) -> None:
    out = _output(**override)
    out["answers"].setdefault("business_impact", _choice("blocked", 0.95))
    labels = LayaLLM(agent=FakeAgent(out)).label(history).labels
    assert labels.confidence <= UNTRUSTED_CONFIDENCE_CAP
    assert "routed to review" in labels.reason


def test_probability_falls_back_to_probabilities(history: TicketHistory) -> None:
    category = _choice("billing", 0.0)
    del category["answer_confidence"]
    category["probabilities"] = {"billing": 0.66, "other": 0.34}
    labels = LayaLLM(agent=FakeAgent(_output(category=category))).label(history).labels
    assert labels.category is Category.BILLING
    assert labels.confidence == pytest.approx(0.66)


@pytest.mark.parametrize("score", [0, 3, "1", 2.0, laya_adapter.FRUSTRATION_ANCHORS[3]])
def test_score_formats(history: TicketHistory, score: Any) -> None:
    out = _output(frustration={"score": score})
    assert 0 <= LayaLLM(agent=FakeAgent(out)).label(history).labels.frustration <= 3


@pytest.mark.parametrize(
    "out",
    [
        {},
        {"answers": {}},
        _output(category=_choice("printers", 0.9)),
        _output(business_impact=_choice("on fire", 0.9)),
        _output(frustration={"score": 7}),
        _output(frustration={"score": "very"}),
        _output(customer_repeating_info={"noul": 1.5}),
        _output(category={"choice": None}),
    ],
)
def test_malformed_output_is_invalid(history: TicketHistory, out: Any) -> None:
    with pytest.raises(LLMInvalidOutput):
        LayaLLM(agent=FakeAgent(out)).label(history)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (TimeoutError("slow"), LLMUnavailable),
        (RuntimeError("CUDA out of memory"), LLMUnavailable),
        (ValueError("bad input"), LLMInvalidOutput),
        (RuntimeError("shape mismatch"), LLMInvalidOutput),
    ],
)
def test_engine_errors(history: TicketHistory, exc: Exception, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        LayaLLM(agent=FakeAgent(exc=exc)).label(history)


def test_missing_laya_raises_clear_error(
    history: TicketHistory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "laya", None)  # makes `import laya` fail
    with pytest.raises(LayaNotInstalled, match=r"effortlens\[laya\]"):
        LayaLLM().label(history)


def test_lazy_agent_and_calibration_dir(
    history: TicketHistory, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = FakeAgent()
    monkeypatch.setitem(sys.modules, "laya", FakeLayaModule(agent))
    llm = LayaLLM(calibration_dir="calib")
    llm.label(history)
    llm.label(history)
    assert agent.loaded == ["calib"]
    assert len(agent.calls) == 2


def test_fit_and_save(
    history: TicketHistory, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    agent = FakeAgent()
    monkeypatch.setitem(sys.modules, "laya", FakeLayaModule(agent, min_rows=2))
    gold = LLMLabels(
        category=Category.SOFTWARE,
        business_impact=BusinessImpact.DEGRADED,
        frustration=1,
        customer_repeating_info=False,
        confidence=1.0,
        reason="gold",
    )
    llm = LayaLLM()
    llm.fit([(history, gold), (history, gold)])
    rows, questions = agent.fit_calls[0]
    assert questions is QUESTIONS
    assert rows[0]["gold"] == {
        "category": "software",
        "business_impact": "degraded",
        "frustration": 1,
        "customer_repeating_info": False,
    }
    assert llm.last_fit_report == {"n_fit": 2}

    with pytest.raises(ValueError, match="at least 2"):
        llm.fit([(history, gold)])

    llm.save_calibration(tmp_path / "calib")
    assert agent.saved == [str(tmp_path / "calib")]


def test_render_state_keeps_recent_messages(make_history: Callable[..., TicketHistory]) -> None:
    long = make_history([("customer", "x" * 30_000), ("customer", "the latest message")])
    state = render_state(long)
    assert len(state) <= laya_adapter.MAX_STATE_CHARS + 50
    assert state.startswith("Subject:")
    assert state.endswith("the latest message")
