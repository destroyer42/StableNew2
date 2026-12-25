"""JOB-OVERHEAD: a job that runs on ComfyUI sends Forge no request, whatever is on Forge's port (hermetic: fakes only)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from src.services import runtime_transition_service as transition
from src.services.runtime_transition_service import (
    RuntimeTransitionCoordinator,
    RuntimeTransitionError,
)
from tests.image_backends.test_comfy_sdxl_warm_hold_382 import Rig

_PORT = 7871


@pytest.fixture
def forge(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The configured Forge address, what listens on this computer, and every request that was tried."""

    state = SimpleNamespace(url=f"http://127.0.0.1:{_PORT}", listening=[], requests=[], probe="free")

    def connections(kind: str) -> list[Any]:
        return [
            SimpleNamespace(
                status=psutil.CONN_LISTEN, laddr=SimpleNamespace(ip=ip, port=port)
            )
            for ip, port in state.listening
        ]

    def request(_session: Any, method: str, url: str, **_kwargs: Any) -> None:
        state.requests.append(f"{method} {url}")
        pytest.fail("a ComfyUI job sent a request to Forge")

    def probe(base_url: str, *, timeout: float) -> str:
        state.requests.append(base_url)
        return state.probe

    monkeypatch.setattr(psutil, "net_connections", connections)
    monkeypatch.setattr("requests.sessions.Session.request", request)
    monkeypatch.setattr("src.api.healthcheck.probe_webui_endpoint", probe)
    monkeypatch.setattr(
        "src.api.webui_runtime_identity.resolve_effective_webui_base_url", lambda *_a: state.url
    )
    return state


def _coordinator(manager: Any = None) -> RuntimeTransitionCoordinator:
    """The real presence check, with no process owner or cache of this computer behind it."""

    return RuntimeTransitionCoordinator(
        webui_manager_getter=lambda: manager,
        comfy_manager_getter=lambda: None,
        svd_service_factory=lambda: SimpleNamespace(clear_model_cache=lambda: None),
        warm_hold_ender=lambda _reason: None,
    )


def test_warm_comfy_jobs_send_forge_no_request_when_it_is_off(
    forge: SimpleNamespace, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, transition=_coordinator())

    rig.run()
    rig.run()

    assert len(rig.client.payloads) == 2
    assert forge.requests == []


def test_a_forge_nobody_here_started_still_refuses_the_job_without_being_asked(
    forge: SimpleNamespace, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, transition=_coordinator())
    forge.listening = [("127.0.0.1", _PORT)]

    with pytest.raises(RuntimeTransitionError, match="without StableNew ownership"):
        rig.run()

    assert rig.client.payloads == []
    assert forge.requests == []


def test_an_owned_forge_is_still_stopped_first_without_being_asked(
    forge: SimpleNamespace, tmp_path: Path
) -> None:
    class Manager:
        owns_process = True
        running = True

        def is_running(self) -> bool:
            return self.running

        def stop_webui(self) -> None:
            self.running = False

    manager = Manager()
    forge.listening = [("127.0.0.1", _PORT)]

    Rig(tmp_path, transition=_coordinator(manager)).run()

    assert manager.running is False
    assert forge.requests == []


def test_a_forge_that_starts_is_seen_by_the_very_next_check(forge: SimpleNamespace) -> None:
    assert transition.webui_endpoint_present() is False
    forge.listening = [("0.0.0.0", _PORT)]
    assert transition.webui_endpoint_present() is True
    assert forge.requests == []


@pytest.mark.parametrize(
    ("url", "listening"),
    [
        ("http://forge.example.test:7871", []),  # another computer
        ("http://127.0.0.1:7871", [("192.0.2.7", _PORT)]),  # the port, but on another address
    ],
)
def test_what_the_port_list_cannot_answer_is_still_asked(
    forge: SimpleNamespace, url: str, listening: list[tuple[str, int]]
) -> None:
    forge.url, forge.listening, forge.probe = url, listening, "occupied"
    assert transition.webui_endpoint_present() is True
    assert forge.requests == [url]


def test_an_unreadable_port_list_leaves_the_request_to_decide(
    forge: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(kind: str) -> list[Any]:
        raise psutil.AccessDenied()

    monkeypatch.setattr(psutil, "net_connections", refused)
    assert transition.webui_endpoint_present() is False
    assert forge.requests == [forge.url]
