"""BACKEND-STATUS-TRUE: the status bar shows the real Forge/ComfyUI state, and Error only for a real failure."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.api import forge_model_residency as residency
from src.controller.backend_status import (
    BackendStatusSource,
    ComfyFacts,
    ForgeFacts,
    derive_comfy_status,
    derive_forge_status,
)
from src.controller.webui_connection_controller import (
    WebUIConnectionController,
    WebUIConnectionState,
)

S = WebUIConnectionState


@pytest.fixture(autouse=True)
def _clean_residency():
    residency.forget_model_residency()
    yield
    residency.forget_model_residency()


def test_ready_with_model_loaded_names_the_short_checkpoint() -> None:
    status = derive_forge_status(
        ForgeFacts(
            connection=S.READY,
            model_state="loaded",
            model_name="SDXL/juggernautXL_v9.safetensors [1a2b3c4d5e]",
        )
    )
    assert status.text == "Forge: model loaded (juggernautXL_v9)"
    assert status.color == "green" and not status.is_error


def test_ready_with_model_unloaded_and_unknown() -> None:
    unloaded = derive_forge_status(ForgeFacts(connection=S.READY, model_state="unloaded"))
    assert unloaded.text == "Forge: running, model unloaded"
    unknown = derive_forge_status(ForgeFacts(connection=S.READY))
    assert unknown.text == "Forge: running"


def test_planned_stop_for_comfy_is_not_an_error_even_when_the_probe_failed() -> None:
    # The controller's own probe says ERROR (nothing answers on the port) while Forge is stopped on purpose.
    status = derive_forge_status(
        ForgeFacts(
            connection=S.ERROR,
            planned_stop_reason="comfy",
            ever_ready=True,
            outage_status="healthy",
        )
    )
    assert status.text == "Forge: stopped for ComfyUI job"
    assert not status.is_error and status.color == "gray"
    assert status.can_launch and not status.can_retry


def test_startup_hold_is_checking_not_an_error() -> None:
    status = derive_forge_status(
        ForgeFacts(connection=S.ERROR, outage_status="unverified", ever_ready=False)
    )
    assert status.text == "Forge: checking"
    assert not status.is_error
    assert not status.can_launch and not status.can_retry


def test_starting_states_are_yellow() -> None:
    assert derive_forge_status(ForgeFacts(connection=S.CONNECTING)).text == "Forge: starting"
    booting = derive_forge_status(ForgeFacts(connection=S.ERROR, starting=True))
    assert booting.text == "Forge: starting" and not booting.is_error
    recovering = derive_forge_status(
        ForgeFacts(
            connection=S.ERROR, outage_status="recovering", outage_message="Restarting Forge."
        )
    )
    assert recovering.text == "Forge: starting" and recovering.detail == "Restarting Forge."


def test_failed_start_is_an_error_with_the_reason() -> None:
    status = derive_forge_status(
        ForgeFacts(
            connection=S.ERROR, start_failure="port 7871 never answered", outage_status="healthy"
        )
    )
    assert status.text == "Forge: Error" and status.is_error and status.color == "red"
    assert "port 7871 never answered" in status.detail
    assert status.can_launch and status.can_retry


def test_failed_start_after_a_planned_stop_is_still_an_error() -> None:
    status = derive_forge_status(
        ForgeFacts(connection=S.ERROR, planned_stop_reason="comfy", start_failure="exit code 1")
    )
    assert status.is_error


def test_crash_is_an_error() -> None:
    status = derive_forge_status(
        ForgeFacts(connection=S.ERROR, crash_note="the process exited on its own (exit code 3)")
    )
    assert status.text == "Forge: Error" and "exit code 3" in status.detail


@pytest.mark.parametrize("health", ["unavailable", "operator_action_required"])
def test_outage_unavailable_or_needing_action_is_an_error(health: str) -> None:
    status = derive_forge_status(
        ForgeFacts(
            connection=S.ERROR, outage_status=health, outage_message="WebUI needs operator action."
        )
    )
    assert status.is_error and status.detail == "WebUI needs operator action."


def test_lost_runtime_with_nothing_planned_is_an_error_but_never_started_is_not() -> None:
    lost = derive_forge_status(
        ForgeFacts(connection=S.ERROR, ever_ready=True, outage_status="healthy")
    )
    assert lost.text == "Forge: not reachable" and lost.is_error
    idle = derive_forge_status(
        ForgeFacts(connection=S.ERROR, ever_ready=False, outage_status="healthy")
    )
    assert idle.text == "Forge: not running" and not idle.is_error and idle.can_launch


def test_disconnected_and_disabled() -> None:
    assert derive_forge_status(ForgeFacts(connection=S.DISCONNECTED)).text == "Forge: not running"
    disabled = derive_forge_status(ForgeFacts(connection=S.DISABLED))
    assert disabled.text == "Forge: disabled" and not disabled.can_launch


def test_a1111_label_is_used_when_the_slot_runs_a1111() -> None:
    assert (
        derive_forge_status(ForgeFacts(connection=S.READY, label="A1111")).text == "A1111: running"
    )


def test_comfy_states() -> None:
    assert (
        derive_comfy_status(ComfyFacts(manager_present=True, running=True)).text
        == "ComfyUI: running"
    )
    assert derive_comfy_status(ComfyFacts()).text == "ComfyUI: stopped"
    dead = derive_comfy_status(ComfyFacts(manager_present=True, exited_unexpectedly=True))
    assert dead.text == "ComfyUI: Error" and dead.is_error


class _Controller:
    def __init__(self, state: S, failure: str | None = None, epoch: int = 0) -> None:
        self._state, self.start_failure, self.ready_epoch = state, failure, epoch

    def get_state(self) -> S:
        return self._state


def _manager(**kw):
    base = {
        "is_running": lambda: False,
        "is_starting_up": lambda: False,
        "owns_process": False,
        "display_facts": SimpleNamespace(last_stop_reason=None, last_crash_note=None),
        "runtime_identity": "forge_webui",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_source_reads_the_hand_off_stop_and_does_not_probe() -> None:
    source = BackendStatusSource(
        connection_controller=_Controller(S.ERROR, epoch=2),
        webui_manager_getter=lambda: _manager(
            display_facts=SimpleNamespace(last_stop_reason="comfy", last_crash_note=None)
        ),
        outage_snapshot_getter=lambda: {"status": "healthy", "message": "WebUI is available."},
        comfy_manager_getter=lambda: SimpleNamespace(is_running=lambda: True, owns_process=True),
    )
    forge, comfy = source.collect()
    assert forge.text == "Forge: stopped for ComfyUI job" and not forge.is_error
    assert comfy.text == "ComfyUI: running"


def test_source_uses_the_residency_the_client_recorded() -> None:
    residency.record_model_loaded("Models/dreamshaper_8.safetensors")
    source = BackendStatusSource(
        connection_controller=_Controller(S.READY, epoch=1),
        webui_manager_getter=lambda: _manager(is_running=lambda: True, owns_process=True),
        outage_snapshot_getter=lambda: {"status": "healthy"},
        comfy_manager_getter=lambda: None,
    )
    assert source.collect()[0].text == "Forge: model loaded (dreamshaper_8)"
    residency.record_model_unloaded()
    assert source.collect()[0].text == "Forge: running, model unloaded"


def test_source_honours_the_connecting_hint_before_the_controller_flips() -> None:
    source = BackendStatusSource(
        connection_controller=_Controller(S.ERROR),
        webui_manager_getter=lambda: None,
        outage_snapshot_getter=lambda: {"status": "healthy"},
        comfy_manager_getter=lambda: None,
    )
    assert source.collect(S.CONNECTING)[0].text == "Forge: starting"


def test_source_survives_broken_readers() -> None:
    def boom():
        raise RuntimeError("no")

    source = BackendStatusSource(
        connection_controller=_Controller(S.DISCONNECTED),
        webui_manager_getter=boom,
        outage_snapshot_getter=boom,
        comfy_manager_getter=boom,
    )
    forge, comfy = source.collect()
    assert forge.text == "Forge: not running" and comfy.text == "ComfyUI: stopped"


def test_residency_short_names_and_reset() -> None:
    assert residency.short_model_name(None) is None
    assert residency.short_model_name("a" * 60) == "a" * 39 + "…"
    residency.record_model_loaded("x.ckpt")
    residency.record_model_loaded(None)
    assert residency.get_model_residency().name == "x.ckpt"
    residency.forget_model_residency()
    assert residency.get_model_residency().state == "unknown"


def test_connection_controller_remembers_a_failed_start_only_while_in_error() -> None:
    controller = WebUIConnectionController()
    assert controller.start_failure is None
    controller.note_start_failure("boom")
    assert controller.get_state() is S.ERROR and controller.start_failure == "boom"
    controller._set_state(S.CONNECTING)
    assert controller.start_failure is None


def test_manager_records_a_planned_stop_and_a_crash_separately() -> None:
    from src.api.webui_process_manager import WebUIProcessConfig, WebUIProcessManager

    manager = WebUIProcessManager(
        WebUIProcessConfig(command=["x"], working_dir=".", base_url="http://127.0.0.1:1")
    )
    try:

        class _Proc:
            stdout = None
            stderr = None

            def poll(self):
                return 0

        manager.display_facts.note_planned_stop("comfy")
        manager._stopping = True
        manager._finalize_process(_Proc())  # type: ignore[arg-type]
        manager._stopping = False
        assert (
            manager.display_facts.last_stop_reason == "comfy"
            and manager.display_facts.last_crash_note is None
        )

        manager._finalize_process(_Proc())  # type: ignore[arg-type]
        assert manager.display_facts.last_stop_reason is None and "exit code 0" in (
            manager.display_facts.last_crash_note or ""
        )
    finally:
        from src.api.webui_process_manager import clear_global_webui_process_manager

        clear_global_webui_process_manager(manager)


def test_observe_response_notes_checkpoint_calls_without_changing_the_response() -> None:
    sentinel = object()
    assert residency.observe_response(None, "/sdapi/v1/txt2img") is None
    assert residency.get_model_residency().state == "unknown"
    assert (
        residency.observe_response(
            sentinel, "/sdapi/v1/options", {"sd_model_checkpoint": "m.safetensors"}
        )
        is sentinel
    )
    assert residency.get_model_residency() == residency.ModelResidency("loaded", "m.safetensors")
    residency.observe_response(sentinel, "/sdapi/v1/unload-checkpoint")
    assert residency.get_model_residency().state == "unloaded"
    residency.observe_response(sentinel, "/sdapi/v1/txt2img")
    assert residency.get_model_residency() == residency.ModelResidency("loaded", "m.safetensors")


def test_a_runtime_transition_announces_why_it_stops_the_webui() -> None:
    from src.services.runtime_transition_service import RuntimeTransitionCoordinator

    notes = []
    manager = SimpleNamespace(
        display_facts=SimpleNamespace(note_planned_stop=notes.append),
        stop_webui=lambda: notes.append("stopped"),
    )
    RuntimeTransitionCoordinator._stop_managed_runtime("a1111_webui", manager, target="comfy")
    assert notes == ["comfy", "stopped"]


def test_forge_left_off_at_start_is_not_an_error_and_can_be_launched() -> None:
    facts = ForgeFacts(
        connection=WebUIConnectionState.ERROR,  # what the periodic probe says of a free endpoint
        outage_status="unverified",
        outage_message="Forge is off because the next job does not need it.",
        start_not_needed=True,
    )
    status = derive_forge_status(facts)

    assert (status.text, status.is_error, status.can_launch) == (
        "Forge: off, not needed",
        False,
        True,
    )
    assert "does not need it" in status.detail
