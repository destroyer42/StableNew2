"""LORA-FITS-LEFT: which LoRAs are not on the PC, and which engine refuses one by itself."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.image_backends import image_backend_types, model_backend_routing
from src.pipeline import image_engine_choice
from src.pipeline.lora_presence import MissingLoras, engine_refuses_missing


def _lora(path: Path, inner: str = "") -> Path:
    table = {
        "__metadata__": {"ss_output_name": inner},
        "w": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
    }
    header = json.dumps(table).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(header)) + header + bytes(4))
    return path


def test_a_lora_is_found_by_its_file_name_in_any_folder_or_the_name_inside(tmp_path: Path) -> None:
    _lora(tmp_path / "soft.safetensors")
    _lora(tmp_path / "sub" / "renamed.safetensors", "Trained Name")
    missing = MissingLoras(lambda: (tmp_path, tmp_path / "absent"))
    assert not any(missing(name) for name in ("soft", "Soft", "sub/renamed", "Trained Name", ""))
    assert missing("gone")


def test_folders_that_say_nothing_prove_nothing(tmp_path: Path) -> None:
    def unreadable() -> tuple[Path, ...]:
        raise OSError("no access")

    for folders in (lambda: (), lambda: (tmp_path,), unreadable):
        assert not MissingLoras(folders)("gone")


@pytest.mark.parametrize(
    ("setting", "required", "refuses"),
    [
        ("forge_webui", None, False),
        ("a1111_webui", None, False),
        ("comfyui", None, True),
        ("automatic", None, False),
        ("forge_webui", "comfyui", True),
        ("comfyui", "forge_webui", False),
    ],
)
def test_only_the_webui_does_not_refuse_a_missing_lora(
    monkeypatch: pytest.MonkeyPatch, setting: str, required: str | None, refuses: bool
) -> None:
    monkeypatch.setattr(
        model_backend_routing, "required_backend_for_model", lambda _model: required
    )
    monkeypatch.setattr(
        image_engine_choice, "image_engine_is_automatic", lambda: setting == "automatic"
    )
    monkeypatch.setattr(image_backend_types, "configured_image_backend_id", lambda: setting)
    assert engine_refuses_missing("model.safetensors") is refuses


def test_a_rework_asks_for_the_engine_of_its_stages(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[object] = []

    def picture_work(model: str, stages: object) -> SimpleNamespace:
        asked.append((model, stages))
        return SimpleNamespace(engine="forge_webui")

    monkeypatch.setattr(image_engine_choice, "picture_work_engine", picture_work)
    assert engine_refuses_missing("model.safetensors", ("adetailer",)) is False
    assert asked == [("model.safetensors", ("adetailer",))]
