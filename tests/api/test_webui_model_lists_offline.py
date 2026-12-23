"""The model lists stay complete while Forge is not running (MODEL-LIST-OFFLINE)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.api.client import DEFAULT_SCHEDULERS
from src.api.webui_resource_service import WebUIResourceService
from src.controller.app_controller_services.offline_model_lists import (
    NOTE_START_BY_HAND,
    NOTE_STARTS_ITSELF,
    forge_note,
    publish_saved_model_lists,
)
from src.pipeline.model_synchronizer import A1111ModelSynchronizer, ModelSynchronizationError


class _Forge:
    """A client that answers only while ``running``; a stopped one returns empty lists, as the real one does."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.running = True

    def _files(self, folder: str) -> list[dict[str, Any]]:
        if not self.running:
            return []
        return [
            {"model_name": file.stem, "filename": str(file)}
            for file in sorted((self.root / "models" / folder).glob("*.safetensors"))
        ]

    def get_models(self) -> list[dict[str, Any]]:
        return self._files("Stable-diffusion")

    def get_vae_models(self) -> list[dict[str, Any]]:
        return self._files("VAE")

    def get_samplers(self) -> list[dict[str, Any]]:
        return [{"name": "Sampler A"}] if self.running else []

    def get_schedulers(self) -> list[str]:
        return ["Schedule A"] if self.running else []

    def get_adetailer_models(self) -> list[str]:
        return ["face_a.pt", "hand_a.pt"] if self.running else []

    def get_adetailer_detectors(self) -> list[str]:
        if not self.running:
            raise ConnectionError("Forge is not running")
        return ["Detector A"]

    def get_upscalers(self) -> list[dict[str, Any]]:
        return []

    def get_hypernetworks(self) -> list[dict[str, Any]]:
        return []


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for folder, names in {"Stable-diffusion": ("alpha", "beta"), "VAE": ("gamma",)}.items():
        directory = tmp_path / "webui" / "models" / folder
        directory.mkdir(parents=True)
        for name in names:
            (directory / f"{name}.safetensors").write_bytes(b"x")
    return tmp_path / "webui"


def _service(root: Path, client: Any) -> WebUIResourceService:
    return WebUIResourceService(
        client=client,
        webui_root=str(root),
        saved_lists_path=root.parent / "state" / "lists.json",
    )


def _names(entries: list[Any]) -> list[str]:
    return sorted(entry.name for entry in entries)


def test_forge_down_at_start_offers_the_saved_lists(root: Path) -> None:
    client = _Forge(root)
    _service(root, client).refresh_all()
    client.running = False

    service = _service(root, client)
    offline = service.offline_resources()

    assert _names(offline["models"]) == ["alpha", "beta"]
    assert _names(offline["vaes"]) == ["gamma"]
    assert offline["samplers"] == ["Sampler A"]
    assert offline["schedulers"] == ["Schedule A"]
    assert offline["adetailer_models"] == ["face_a.pt", "hand_a.pt"]
    assert offline["adetailer_detectors"] == ["Detector A"]
    assert _names(service.list_models()) == ["alpha", "beta"]
    assert service.models_from_saved_copy is True


def test_forge_down_with_no_saved_list_reads_the_folder_even_when_models_is_a_link(
    root: Path, tmp_path: Path
) -> None:
    moved = tmp_path / "other-drive"
    (root / "models").rename(moved)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(moved), str(root / "models"))
    else:
        os.symlink(moved, root / "models", target_is_directory=True)
    client = _Forge(root)
    client.running = False

    service = _service(root, client)

    assert _names(service.list_models()) == ["alpha", "beta"]
    assert service.models_from_saved_copy is True


def test_a_deleted_file_is_not_offered(root: Path) -> None:
    client = _Forge(root)
    _service(root, client).refresh_all()
    client.running = False
    (root / "models" / "Stable-diffusion" / "beta.safetensors").unlink()

    assert _names(_service(root, client).list_models()) == ["alpha"]


def test_an_empty_answer_never_replaces_the_saved_list_and_a_good_one_does(root: Path) -> None:
    client = _Forge(root)
    service = _service(root, client)
    service.refresh_all()
    client.running = False

    empty = service.refresh_all()
    assert _names(empty["models"]) == ["alpha", "beta"]
    assert empty["samplers"] == ["Sampler A"]
    assert empty["schedulers"] == ["Schedule A"]
    assert empty["adetailer_models"] == ["face_a.pt", "hand_a.pt"]
    assert empty["adetailer_detectors"] == ["Detector A"]
    assert service.models_from_saved_copy is True

    client.running = True
    (root / "models" / "Stable-diffusion" / "delta.safetensors").write_bytes(b"x")
    assert _names(service.list_models()) == ["alpha", "beta", "delta"]
    assert service.models_from_saved_copy is False
    client.running = False
    assert _names(service.list_models()) == ["alpha", "beta", "delta"]


def test_the_clients_built_in_schedulers_do_not_hide_the_list_last_seen(root: Path) -> None:
    client = _Forge(root)
    service = _service(root, client)
    service.refresh_all()
    client.get_schedulers = lambda: list(DEFAULT_SCHEDULERS)  # what the real client says when down

    assert service.refresh_all()["schedulers"] == ["Schedule A"]


def test_a_new_live_detector_list_replaces_the_saved_one(root: Path) -> None:
    client = _Forge(root)
    service = _service(root, client)
    service.refresh_all()
    client.get_adetailer_models = lambda: ["face_b.pt"]
    assert service.list_adetailer_models() == ["face_b.pt"]
    client.get_adetailer_models = lambda: []
    assert _service(root, client).offline_resources()["adetailer_models"] == ["face_b.pt"]


def test_a_first_start_with_nothing_saved_offers_the_safe_defaults(root: Path) -> None:
    client = _Forge(root)
    client.running = False
    service = _service(root, client)

    for lists in (service.offline_resources(), service.refresh_all()):
        assert lists["schedulers"] == list(DEFAULT_SCHEDULERS)
        assert lists["samplers"] == lists["adetailer_models"] == lists["adetailer_detectors"] == []


def test_a_saved_list_from_another_webui_folder_is_ignored(root: Path, tmp_path: Path) -> None:
    client = _Forge(root)
    _service(root, client).refresh_all()
    client.running = False
    other = WebUIResourceService(
        client=client,
        webui_root=str(tmp_path / "elsewhere"),
        saved_lists_path=root.parent / "state" / "lists.json",
    )

    assert other.list_models() == []
    assert other.models_from_saved_copy is False


def test_a_model_forge_does_not_have_fails_the_job_by_name() -> None:
    client = SimpleNamespace(
        get_current_model=lambda: "alpha",
        set_model=lambda name: False,
        options_write_enabled=True,
    )

    with pytest.raises(ModelSynchronizationError, match="requested='beta'"):
        A1111ModelSynchronizer(client).synchronize("beta")


@pytest.mark.parametrize(
    ("saved", "autostart", "expected"),
    [(True, True, NOTE_STARTS_ITSELF), (True, False, NOTE_START_BY_HAND), (False, True, "")],
)
def test_the_picker_note_says_only_what_is_true(
    saved: bool, autostart: bool, expected: str
) -> None:
    controller = SimpleNamespace(
        resource_service=SimpleNamespace(models_from_saved_copy=saved),
        webui_process_manager=SimpleNamespace(autostart_enabled=autostart),
    )

    assert forge_note(controller) == expected


def test_start_up_publishes_saved_lists_but_never_over_a_live_answer() -> None:
    published: list[dict[str, Any]] = []
    controller = SimpleNamespace(
        resource_service=SimpleNamespace(offline_resources=lambda: {"models": ["saved"]}),
        state=SimpleNamespace(resources={}),
        _emit_webui_resources_updated=published.append,
        _background_tasks=SimpleNamespace(
            submit=lambda key, work, *, on_result, **_: on_result(work())
        ),
    )

    publish_saved_model_lists(controller)
    assert published[0]["models"] == ["saved"]

    controller.state.resources = {"models": ["live"]}
    publish_saved_model_lists(controller)
    assert len(published) == 1


def test_forge_off_still_fills_every_list_and_shows_files_added_since(root: Path) -> None:
    client = _Forge(root)
    client.get_upscalers = lambda: [{"name": "Built-in"}] if client.running else []
    (root / "embeddings").mkdir()
    (root / "embeddings" / "emb.pt").write_bytes(b"x")
    _service(root, client).refresh_all()
    client.running = False
    (root / "models" / "Stable-diffusion" / "new.safetensors").write_bytes(b"x")
    (root / "models" / "VAE" / "newvae.safetensors").write_bytes(b"x")
    (root / "models" / "VAE" / "notes.txt").write_bytes(b"x")
    service = _service(root, client)

    for lists in (service.offline_resources(), service.refresh_all()):
        assert _names(lists["models"]) == ["alpha", "beta", "new"]
        assert len(lists["vaes"]) == 2 and any("newvae" in n for n in _names(lists["vaes"]))
        assert _names(lists["upscalers"]) == ["Built-in"]
        assert _names(lists["embeddings"]) == ["emb"]
