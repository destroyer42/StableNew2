"""BACKEND-STATUS-PHONE: the ``backend_status`` section says what the PC's status bar says, per state, and marks a
saved model list. Nothing is probed: the section only reads the status reader and the resource service it is given."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.api.webui_model_lists import SavedModelLists
from src.app.phone_control.sections_backends import FEATURE, BackendSection, section_sources
from src.controller.backend_status import (
    ComfyFacts,
    ForgeFacts,
    derive_comfy_status,
    derive_forge_status,
)
from src.controller.webui_connection_controller import WebUIConnectionState

NOW = 1_800_000_000.0  # 2027-01-15T08:00:00Z


class _Source:
    def __init__(self, forge: ForgeFacts, comfy: ComfyFacts) -> None:
        self.forge, self.comfy = forge, comfy

    def collect(self) -> tuple[Any, Any]:
        return derive_forge_status(self.forge), derive_comfy_status(self.comfy)


class _Lists:
    def __init__(self, stamp: float | None) -> None:
        self.stamp = stamp

    def seen_at(self, key: str) -> float | None:
        assert key == "models"
        return self.stamp


def _app(
    forge: ForgeFacts,
    comfy: ComfyFacts = ComfyFacts(),
    *,
    saved: bool = False,
    stamp: float | None = None,
) -> Any:
    return SimpleNamespace(
        backend_status_source=_Source(forge, comfy),
        resource_service=SimpleNamespace(models_from_saved_copy=saved, saved_lists=_Lists(stamp)),
    )


def _body(section: BackendSection) -> dict[str, Any]:
    (found,) = section.sections()
    return dict(found.body)


READY = WebUIConnectionState.READY


@pytest.mark.parametrize(
    ("facts", "state", "problem"),
    [
        (ForgeFacts(connection=READY), "running", False),
        (
            ForgeFacts(connection=READY, model_state="loaded", model_name="secret"),
            "model loaded",
            False,
        ),
        (ForgeFacts(connection=WebUIConnectionState.CONNECTING), "starting", False),
        (ForgeFacts(), "not running", False),
        (ForgeFacts(planned_stop_reason="comfy"), "stopped for ComfyUI job", False),
        (ForgeFacts(start_failure="C:/somewhere/broke"), "Error", True),
        (ForgeFacts(connection=WebUIConnectionState.DISABLED), "disabled", False),
    ],
)
def test_forge_states_are_the_pcs_words_without_names_or_reasons(
    facts: ForgeFacts, state: str, problem: bool
) -> None:
    entry = _body(BackendSection(_app(facts), clock=lambda: NOW))["engines"][0]

    assert entry == {"id": "forge", "name": "Forge", "state": state, "problem": problem}


@pytest.mark.parametrize(
    ("facts", "state", "problem"),
    [
        (ComfyFacts(manager_present=True, running=True), "running", False),
        (ComfyFacts(), "stopped", False),
        (ComfyFacts(manager_present=True, exited_unexpectedly=True), "Error", True),
    ],
)
def test_comfy_states(facts: ComfyFacts, state: str, problem: bool) -> None:
    entry = _body(BackendSection(_app(ForgeFacts(), facts), clock=lambda: NOW))["engines"][1]

    assert entry == {"id": "comfy", "name": "ComfyUI", "state": state, "problem": problem}


def test_an_engine_that_stopped_says_when_it_was_last_read_running() -> None:
    app = _app(ForgeFacts(connection=READY), ComfyFacts(manager_present=True, running=True))
    now = [NOW]
    section = BackendSection(app, clock=lambda: now[0])
    assert "seen_at" not in _body(section)["engines"][1]

    app.backend_status_source.comfy = ComfyFacts()
    app.backend_status_source.forge = ForgeFacts()
    now[0] = NOW + 600
    body = _body(section)

    assert [entry["seen_at"] for entry in body["engines"]] == ["2027-01-15T08:00:00Z"] * 2
    assert body["saved_model_list"] == {"seen_at": "2027-01-15T08:00:00Z"}
    now[0] = NOW + 900
    assert _body(section) == body  # unchanged, so it is not sent again


def test_a_running_forge_with_a_live_list_marks_nothing() -> None:
    body = _body(
        BackendSection(_app(ForgeFacts(connection=READY), stamp=NOW - 50), clock=lambda: NOW)
    )

    assert "saved_model_list" not in body


def test_a_saved_copy_is_as_old_as_forges_last_answer_even_while_it_runs() -> None:
    app = _app(ForgeFacts(connection=READY), saved=True, stamp=NOW - 3600)

    body = _body(BackendSection(app, clock=lambda: NOW))

    assert body["saved_model_list"] == {"seen_at": "2027-01-15T07:00:00Z"}


def test_a_list_nobody_dated_is_marked_without_an_age() -> None:
    body = _body(BackendSection(_app(ForgeFacts(), saved=True), clock=lambda: NOW))

    assert body["saved_model_list"] == {}
    assert "seen_at" not in body["engines"][0]


def test_without_a_status_reader_there_is_no_section() -> None:
    assert BackendSection(SimpleNamespace()).sections() == ()


def test_only_a_gateway_that_lists_the_feature_gets_it() -> None:
    (source,) = section_sources(SimpleNamespace(app=None))  # type: ignore[arg-type]

    assert source.feature == FEATURE == "backend_status"


def test_a_saved_list_keeps_when_it_was_answered(tmp_path) -> None:
    lists = SavedModelLists(tmp_path / "lists.json", tmp_path)
    assert lists.seen_at("models") is None
    lists.save("models", [{"name": "a"}])

    stamp = lists.seen_at("models")

    assert stamp is not None
    assert SavedModelLists(tmp_path / "lists.json", tmp_path).seen_at("models") == pytest.approx(
        stamp, abs=5
    )
