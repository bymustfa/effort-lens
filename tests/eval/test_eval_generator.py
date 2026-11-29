"""The demo generator is deterministic and does not touch data/demo in tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from effortlens.eval.dataset import load_dataset

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "generate_demo.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_demo", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclasses look the module up while the class body runs.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_same_seed_same_bytes(tmp_path: Path) -> None:
    gen = _load()
    a = gen.generate(tmp_path / "a")
    b = gen.generate(tmp_path / "b")
    for pa, pb in zip(a, b, strict=True):
        assert pa.read_bytes() == pb.read_bytes()
    tickets, labels = load_dataset(*a)
    assert len(tickets) == len(labels) > 0


def test_other_seed_differs(tmp_path: Path) -> None:
    gen = _load()
    a, _ = gen.generate(tmp_path / "a")
    b, _ = gen.generate(tmp_path / "b", seed=gen.SEED + 1)
    assert a.read_bytes() != b.read_bytes()


def test_committed_files_match_generator(tmp_path: Path) -> None:
    gen = _load()
    for fresh in gen.generate(tmp_path):
        committed = SCRIPT.parents[1] / "data" / "demo" / fresh.name
        assert fresh.read_bytes() == committed.read_bytes(), f"regenerate {committed}"


def test_generator_does_not_use_scoring() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "core.scoring" not in source and "compute_score" not in source
