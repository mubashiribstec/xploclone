"""In-model cancel and progress hooks (2026-12-07, owner incident)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from api import cancel_hooks

ROOT = Path(__file__).resolve().parents[1]


class FakeModule:
    """Enough of torch.nn.Module: named_modules + forward pre-hooks."""

    def __init__(self, name: str, children: list[FakeModule] | None = None) -> None:
        self._name = name
        self.children = children or []
        self.hooks: list[object] = []

    def named_modules(self):  # type: ignore[no-untyped-def]
        yield "", self
        for c in self.children:
            yield from c.named_modules()

    def register_forward_pre_hook(self, fn):  # type: ignore[no-untyped-def]
        self.hooks.append(fn)

    def __call__(self) -> None:
        for h in self.hooks:
            h(self, ())  # type: ignore[operator]
        for c in self.children:
            c()


def _layer_class(name: str) -> type:
    return type(name, (FakeModule,), {})


Qwen3DecoderLayer = _layer_class("Qwen3DecoderLayer")
LlamaBlock = _layer_class("LlamaBlock")


def _model() -> FakeModule:
    layers = [Qwen3DecoderLayer(f"l{i}") for i in range(4)]
    return FakeModule("root", [FakeModule("llm", layers), LlamaBlock("b")])


def test_all_copies_are_identical() -> None:
    a = (ROOT / "api" / "cancel_hooks.py").read_text()
    for service in ("urdu_engine", "qwen_engine"):
        assert (ROOT / service / "cancel_hooks.py").read_text() == a


def test_install_hooks_layers_only_and_is_idempotent() -> None:
    model = _model()
    assert cancel_hooks.install([model]) == 5
    assert cancel_hooks.install([model]) == 5
    assert all(len(m.hooks) == 1 for _n, m in model.named_modules() if cancel_hooks.is_layer(m))
    assert model.hooks == []  # the root is not a layer


def test_cancel_stops_inside_the_model_and_counts_progress() -> None:
    model = _model()
    cancel_hooks.install([model])
    event = threading.Event()
    calls: list[str] = []

    def on_layer(m: object) -> None:
        calls.append(type(m).__name__)
        if len(calls) == 3:
            event.set()  # cancel arrives while the model runs

    with pytest.raises(cancel_hooks.CancelledInModel), cancel_hooks.watching(event, on_layer):
        model()
    assert len(calls) == 3  # stopped at the next layer, not at the end


def test_no_job_attached_means_hooks_do_nothing() -> None:
    model = _model()
    cancel_hooks.install([model])
    model()  # no exception, no callback


def test_flags_are_per_thread() -> None:
    model = _model()
    cancel_hooks.install([model])
    cancelled = threading.Event()
    cancelled.set()
    errors: list[str] = []

    def other_thread() -> None:
        try:
            model()  # this thread has no job attached
        except cancel_hooks.CancelledInModel:
            errors.append("leaked")

    with cancel_hooks.watching(cancelled):
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
    assert errors == []


def test_roots_of_engine_object() -> None:
    class Engine:
        def __init__(self) -> None:
            self.t3 = _model()
            self.s3gen = _model()
            self.sr = 24000

    assert len(cancel_hooks.roots_of(Engine())) == 2
    assert cancel_hooks.roots_of(object()) == []
