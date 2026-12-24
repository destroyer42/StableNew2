"""New model files in subfolders, and new upscalers, show before Forge has run (MODEL-SUBFOLDER-LISTS)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.api import webui_resources
from src.api.webui_resource_service import WebUIResourceService
from src.app.site_phone_preview_host import PhonePreviewHost
from src.controller.pipeline_controller_services.upscaler_admission import listed_upscaler_names
from src.image_backends import model_backend_routing as routing


def _put(root: Path, *relative: str) -> None:
    for name in relative:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"x")


def _service(root: Path, client: Any = None) -> WebUIResourceService:
    return WebUIResourceService(
        client=client, webui_root=str(root), saved_lists_path=root.parent / "state" / "lists.json"
    )


def _names(entries: list[Any]) -> list[str]:
    return sorted(entry.name for entry in entries)


def _link_folder(target: Path, link: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


class _Forge:
    """Answers with Forge's names for the files it was started with, or nothing once stopped."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.running = True

    def get_models(self) -> list[dict[str, Any]]:
        if not self.running:
            return []
        folder = self.root / "models" / "Stable-diffusion"
        return [
            {
                "model_name": "_".join(file.relative_to(folder).parts).rsplit(".", 1)[0],
                "title": str(file.relative_to(folder)),
                "filename": str(file),
            }
            for file in sorted(folder.rglob("*.safetensors"))
        ]

    def get_vae_models(self) -> list[dict[str, Any]]:
        if not self.running:
            return []
        return [
            {"model_name": file.name, "filename": str(file)}
            for file in sorted((self.root / "models" / "VAE").rglob("*.safetensors"))
        ]

    def get_upscalers(self) -> list[dict[str, Any]]:
        if not self.running:
            return []
        return [{"name": name} for name in ("None", "Lanczos", "Nearest", "old_4x")]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    webui = tmp_path / "webui"
    webui.mkdir()
    return webui


def test_a_checkpoint_in_a_subfolder_has_the_name_forge_gives_it(root: Path) -> None:
    models = "models/Stable-diffusion"
    _put(
        root,
        f"{models}/top.safetensors",
        f"{models}/sdxl/new.safetensors",
        f"{models}/sdxl/deeper/other.ckpt",
        f"{models}/sdxl/quant.gguf",
        f"{models}/sdxl/notes.txt",
        f"{models}/sdxl/new.preview.png",
        f"{models}/sdxl/side.vae.safetensors",
    )

    found = {entry.name: entry.display_name for entry in _service(root).offline_models()}

    assert found == {
        "top": "top",
        "sdxl_new": os.path.join("sdxl", "new.safetensors"),
        "sdxl_deeper_other": os.path.join("sdxl", "deeper", "other.ckpt"),
        "sdxl_quant": os.path.join("sdxl", "quant.gguf"),
    }


def test_new_subfolder_files_join_the_saved_lists_and_nothing_shows_twice(root: Path) -> None:
    _put(root, "models/Stable-diffusion/sdxl/seen.safetensors", "models/VAE/x/seen_vae.safetensors")
    client = _Forge(root)
    live = _service(root, client).refresh_all()
    assert _names(live["models"]) == ["sdxl_seen"]
    client.running = False
    _put(root, "models/Stable-diffusion/sdxl/new.safetensors", "models/VAE/y/new_vae.safetensors")

    offline = _service(root, client).offline_resources()

    assert _names(offline["models"]) == ["sdxl_new", "sdxl_seen"]
    assert _names(offline["vaes"]) == ["new_vae.safetensors", "seen_vae.safetensors"]

    client.running = True
    again = _service(root, client).refresh_all()
    assert _names(again["models"]) == ["sdxl_new", "sdxl_seen"]
    assert _names(again["vaes"]) == ["new_vae.safetensors", "seen_vae.safetensors"]


def test_vaes_are_named_by_file_name_from_any_depth(root: Path) -> None:
    _put(
        root,
        "models/VAE/a/b/deep.safetensors",
        "models/VAE/a/same.pt",
        "models/VAE/c/same.pt",
        "models/VAE/a/notes.txt",
        "models/VAE/.cache/hidden.safetensors",
        "models/Stable-diffusion/sdxl/beside.vae.safetensors",
        "models/Stable-diffusion/sdxl/checkpoint.safetensors",
    )

    assert _names(_service(root).offline_vaes()) == [
        "beside.vae.safetensors",
        "deep.safetensors",
        "same.pt",
    ]


def test_new_upscaler_files_show_beside_the_saved_list(root: Path) -> None:
    client = _Forge(root)
    _service(root, client).list_upscalers()
    client.running = False
    _put(
        root,
        "models/ESRGAN/old_4x.pth",
        "models/ESRGAN/new_2x.safetensors",
        "models/ESRGAN/more/nested_4x.pt",
        "models/ESRGAN/more/nested_4x.pth",
        "models/ESRGAN/notes.txt",
        "models/ESRGAN/new_2x.preview.png",
    )

    found = _service(root, client).offline_upscalers()

    assert sorted(entry.name for entry in found) == [
        "Lanczos",
        "Nearest",
        "None",
        "nested_4x",
        "new_2x",
        "old_4x",
    ]
    # A list with offline entries is never a reason to refuse a job.
    assert listed_upscaler_names(SimpleNamespace(resources={"upscalers": found})) == ()


def test_upscalers_without_a_saved_list_come_from_the_folder_and_below(root: Path) -> None:
    _put(root, "models/ESRGAN/top.pth", "models/ESRGAN/sub/below.pth", "models/ESRGAN/readme.md")

    assert _names(_service(root).offline_upscalers()) == ["below", "top"]


def test_a_linked_folder_is_read_and_a_folder_loop_ends(root: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "other-drive"
    _put(elsewhere, "moved.safetensors")
    models = root / "models" / "Stable-diffusion"
    _put(models, "top.safetensors")
    _link_folder(elsewhere, models / "linked")
    _link_folder(models, models / "loop")
    _link_folder(models, elsewhere / "back")

    assert _names(_service(root).offline_models()) == ["linked_moved", "top"]


def test_a_single_file_linked_away_is_not_offered(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.safetensors"
    outside.write_bytes(b"x")
    models = root / "models" / "Stable-diffusion"
    _put(models, "sub/real.safetensors")
    try:
        os.symlink(outside, models / "sub" / "away.safetensors")
    except OSError:
        pytest.skip("this account may not create file links")

    assert _names(_service(root).offline_models()) == ["sub_real"]


def test_the_walk_stops_at_its_file_bound(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _put(root, *(f"models/Stable-diffusion/sub/{n}.safetensors" for n in range(5)))
    monkeypatch.setattr(webui_resources, "_MAX_FILES", 3)

    assert len(_service(root).offline_models()) == 3


def test_the_phone_gets_subfolder_models_read_off_the_tk_thread(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routing, "_OFFERS", (lambda: (),))
    _put(root, "models/Stable-diffusion/sdxl/new.safetensors")
    service = _service(root)
    on_tk = False
    read_on_tk: list[bool] = []

    def dispatch(callback: Any) -> None:
        nonlocal on_tk
        on_tk = True
        try:
            callback()
        finally:
            on_tk = False

    def offline_models() -> list[Any]:
        read_on_tk.append(on_tk)
        return service.offline_models()

    app = SimpleNamespace(
        _is_shutting_down=False,
        _ui_dispatch=dispatch,
        app_state=SimpleNamespace(resources={}),
        resource_service=SimpleNamespace(offline_models=offline_models),
    )

    lists = PhonePreviewHost(app, Mock(), tmp_path / "records.jsonl").gateway_resources()

    assert _names(lists["models"]) == ["sdxl_new"]
    assert read_on_tk == [False]
