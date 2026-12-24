"""OOM-FIRST-AID: the first aid's hands touch only a runtime StableNew owns, through its owner. Fakes only."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.controller import memory_engine_care as care_module
from src.controller.engine_failure_brake import COMFY, FORGE
from src.controller.memory_engine_care import DIFFUSERS, SVD, EngineCare


def forge(owned: bool, restarts: list) -> SimpleNamespace:
    return SimpleNamespace(
        owns_process=owned,
        endpoint="http://127.0.0.1:1",
        restart_webui=lambda **options: restarts.append(options) or True,
    )


@pytest.mark.parametrize(
    ("owned", "outcome", "expected"),
    [(True, "acknowledged", True), (True, "failed", False), (False, "acknowledged", False)],
)
def test_forge_is_unloaded_only_when_owned_and_only_its_answer_counts(
    monkeypatch, owned, outcome, expected
) -> None:
    asked = []

    class Client:
        def __init__(self, base_url: str) -> None:
            asked.append(base_url)

        def free_vram(self, *, unload_model, operation_evidence) -> bool:
            operation_evidence["unload_checkpoint"] = {"outcome": outcome}
            return True

    ports = "src.controller.ports.default_runtime_ports.DefaultImageRuntimePorts"
    monkeypatch.setattr(
        f"{ports}.create_client", lambda _self, *, base_url: Client(base_url=base_url)
    )
    assert EngineCare(lambda: forge(owned, [])).unload(FORGE) is expected
    assert asked == (["http://127.0.0.1:1"] if owned else [])


def test_forge_is_restarted_through_its_manager_only_when_owned() -> None:
    restarts: list = []
    assert EngineCare(lambda: forge(True, restarts)).restart(FORGE) is True
    assert EngineCare(lambda: forge(False, restarts)).restart(FORGE) is False
    assert EngineCare(lambda: None).restart(FORGE) is False
    assert restarts == [{"wait_ready": True, "max_attempts": 1}]


class Comfy:
    configured_base_url = "http://127.0.0.1:1"

    def __init__(self, *, owned: bool = True, running: bool = True, autostart: bool = True) -> None:
        self.owns_process, self.running, self.done = owned, running, []
        self.config = SimpleNamespace(autostart_enabled=autostart)

    def is_running(self) -> bool:
        return self.running

    def stop(self, *, reason: str) -> bool:
        self.done.append("stop")
        return True

    def restart(self, *, wait_ready: bool) -> bool:
        self.done.append("restart")
        return True


@pytest.fixture
def comfy(monkeypatch):
    def use(manager, last=None, endpoint="free"):
        monkeypatch.setattr(care_module, "_comfy_managers", lambda: (manager, last or manager))
        monkeypatch.setattr(
            "src.video.comfy_healthcheck.probe_comfy_endpoint", lambda _url: endpoint
        )
        monkeypatch.setattr(
            "src.services.runtime_warm_hold.end_runtime_warm_hold", lambda _reason: None
        )
        monkeypatch.setattr(
            "src.video.comfy_api_client.ComfyApiClient",
            lambda base_url: SimpleNamespace(free_memory=lambda: manager.done.append("free")),
        )
        return EngineCare(lambda: None)

    return use


def test_an_owned_comfyui_is_freed_and_stopped_for_the_next_job_to_start(comfy) -> None:
    manager = Comfy()
    care = comfy(manager)
    assert care.unload(COMFY) and care.restart(COMFY)
    assert manager.done == ["free", "stop"]


def test_without_autostart_comfyui_is_restarted_here(comfy) -> None:
    manager = Comfy(autostart=False)
    assert comfy(manager).restart(COMFY) and manager.done == ["restart"]


def test_a_foreign_comfyui_is_never_touched(comfy) -> None:
    manager = Comfy(owned=False)
    care = comfy(manager, endpoint="ready")
    assert not care.unload(COMFY) and not care.restart(COMFY)
    assert manager.done == []


def test_our_comfyui_that_is_already_stopped_gave_its_memory_back(comfy) -> None:
    care = comfy(None, last=Comfy(running=False))
    assert care.unload(COMFY) and care.restart(COMFY)
    assert not comfy(None, last=Comfy(running=False), endpoint="ready").unload(COMFY)


def test_svd_drops_its_cache_but_cannot_be_restarted_and_diffusers_ends_by_itself(
    monkeypatch,
) -> None:
    cleared = []
    monkeypatch.setattr(
        "src.video.svd_service.SVDService",
        lambda: SimpleNamespace(clear_model_cache=lambda: cleared.append(1)),
    )
    care = EngineCare(lambda: None)
    assert care.unload(SVD) and cleared == [1] and not care.restart(SVD)
    assert care.unload(DIFFUSERS) and care.restart(DIFFUSERS)
