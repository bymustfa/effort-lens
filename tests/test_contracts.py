from pathlib import Path

from effortlens.config import AppConfig, load_config
from effortlens.core.models import Mode
from effortlens.worker.queue import enqueue


def test_example_config_matches_defaults() -> None:
    example = load_config(Path(__file__).parent.parent / "config.example.yaml")
    defaults = AppConfig()
    assert example.weights == defaults.weights
    assert example.mode is Mode.DRY_RUN
    assert example.escalation.routes["hardware"] == "#support-hardware"


def test_enqueue_is_idempotent(session) -> None:  # type: ignore[no-untyped-def]
    assert enqueue(session, "1001", "evt-1") is True
    assert enqueue(session, "1001", "evt-1") is False
    assert enqueue(session, "1001", "evt-2") is True


def test_make_history(make_history) -> None:  # type: ignore[no-untyped-def]
    h = make_history([("customer", "a"), ("agent", "b"), ("customer", "c")])
    assert [c.author_role for c in h.comments] == ["customer", "agent", "customer"]
