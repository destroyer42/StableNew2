"""COMFY-EXIT-REASON: every path that stops ComfyUI names itself for the manager's exit log line."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.services.runtime_transition_service import RUNTIME_COMFY, RuntimeTransitionCoordinator
from src.services.runtime_warm_hold import RuntimeWarmHold


class _Manager:
    pid = 4321

    def __init__(self) -> None:
        self.owns_process = True
        self.reasons: list[str] = []

    def is_running(self) -> bool:
        return not self.reasons

    def stop(self, *, grace_seconds: float = 5.0, reason: str = "requested") -> bool:
        self.reasons.append(reason)
        return True


def test_app_close_through_the_shutdown_coordinator(monkeypatch) -> None:
    from src.controller.app_controller_services import shutdown_coordinator as shutdown

    manager = _Manager()
    monkeypatch.setattr(shutdown, "get_global_comfy_process_manager", lambda: manager)
    assert shutdown.release_owned_comfy(1.0) == "released"
    assert manager.reasons == ["app closing"]


def test_window_close_without_a_controller(monkeypatch) -> None:
    from src.gui.main_window_v2 import MainWindowV2

    manager = _Manager()
    monkeypatch.setattr(
        "src.video.comfy_process_manager.get_global_comfy_process_manager", lambda: manager
    )
    window = MagicMock()
    window._disposed = window._owns_ui_dispatcher = False
    window.app_controller = window.webui_process_manager = None
    MainWindowV2.cleanup(window)
    assert manager.reasons == ["app window closing"]


def test_exit_handler(monkeypatch) -> None:
    from src import main

    manager = _Manager()
    monkeypatch.setattr(main, "get_global_comfy_process_manager", lambda: manager)
    main._emergency_comfy_cleanup()
    assert manager.reasons == ["app exit handler"]


@pytest.mark.parametrize(
    ("target", "reason"),
    [("forge_webui", "engine change to forge_webui"), (None, "engine change")],
)
def test_engine_change(target, reason) -> None:
    manager = _Manager()
    RuntimeTransitionCoordinator._stop_managed_runtime(RUNTIME_COMFY, manager, target=target)
    assert manager.reasons == [reason]


def _image_backend(manager: _Manager):
    from src.image_backends.comfy_image_backend import ComfyImageBackend as backend

    fake = SimpleNamespace(_process_manager=manager)
    fake._resolve_process_manager = lambda *_args: manager
    return backend, fake


def _video_backend(manager: _Manager):
    from src.video.comfy_workflow_backend import ComfyWorkflowVideoBackend as backend

    return backend, SimpleNamespace(_resolve_process_manager=lambda: manager)


@pytest.mark.parametrize(
    ("build", "expected"),
    [(_image_backend, "released by the image backend"), (_video_backend, "video backend release")],
)
def test_release_by_a_backend(build, expected) -> None:
    manager = _Manager()
    backend, fake = build(manager)
    assert backend._release_owned_runtime(fake)["released"] is True
    assert manager.reasons == [expected]


@pytest.mark.parametrize("build", [_image_backend, _video_backend])
@pytest.mark.parametrize(
    ("end", "reason"),
    [
        (lambda hold: hold.expire(1), "warm hold ended: idle_grace_elapsed"),
        (lambda hold: hold.end(reason="forge job"), "warm hold ended: forge job"),
    ],
)
def test_idle_release_and_end_of_the_warm_hold(monkeypatch, build, end, reason) -> None:
    manager = _Manager()
    backend, fake = build(manager)
    hold = RuntimeWarmHold(
        spawn=lambda **_kwargs: None,
        add_shutdown_listener=lambda _listener: None,
        shutdown_requested=lambda: False,
        identity_reader=lambda _runtime: None,
    )
    fake._warm_hold = hold
    fake._keep_warm_grace = lambda *_args: 60.0
    fake._owned_running_pid = lambda: manager.pid
    fake._release_owned_runtime = lambda *args: backend._release_owned_runtime(fake, *args)
    fake._sequence_warm_pid = fake._sequence_warm_key = None
    if build is _image_backend:
        backend._hold_owned_runtime(fake, ("family", "model"))
    else:
        spec = SimpleNamespace()
        monkeypatch.setattr(
            "src.video.comfy_workflow_backend._keep_warm_seconds", lambda _spec: 60.0
        )
        backend._hold_owned_runtime(fake, spec, ("family", "model"))
    end(hold)
    assert manager.reasons == [reason]
