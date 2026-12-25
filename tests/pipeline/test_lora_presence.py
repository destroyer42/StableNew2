"""LORA-FITS-LEFT: which LoRAs are not on the PC, and which engine refuses one by itself."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.image_backends import image_backend_types, model_backend_routing
from src.pipeline import image_engine_choice, lora_presence
from src.pipeline.batch_extras_fit import ExtrasFit
from src.pipeline.lora_presence import (
    NOT_ON_PC,
    OTHER_CAPITALS,
    MissingLoras,
    engine_refuses_missing,
)
from src.pipeline.run_stage_handlers import StageRunContext
from src.video.after_clip import step_warnings_of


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


@pytest.mark.parametrize(("refuses", "stays"), [(False, False), (True, True)])
def test_other_capitals_are_named_when_the_engine_would_not_find_them(
    tmp_path: Path, refuses: bool, stays: bool
) -> None:
    """LORA-FITS-2: the WebUI takes the file's capitals only; ComfyUI and Diffusers do not mind them."""

    _lora(tmp_path / "soft.safetensors", "Trained Name")
    missing = MissingLoras(lambda: (tmp_path,))
    fit = ExtrasFit("", missing=missing, engine_refuses_missing=refuses)
    text = "a <lora:Soft:1> b <lora:soft:1> c <lora:Trained Name:1>"

    kept = fit.filter_text(text, SimpleNamespace(), SimpleNamespace())  # type: ignore[arg-type]

    assert ("<lora:Soft:1>" in kept) is stays
    assert "<lora:soft:1>" in kept and "<lora:Trained Name:1>" in kept
    assert fit.left_out == ({} if stays else {("LoRA", "Soft"): OTHER_CAPITALS})


def test_a_lora_removed_after_queueing_is_named_in_the_jobs_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LORA-FITS-2: the WebUI still makes the picture, so the run says what it went without."""

    _lora(tmp_path / "kept.safetensors")
    monkeypatch.setattr(lora_presence, "lora_folders", lambda: (tmp_path,))
    job = SimpleNamespace(
        positive_prompt="x <lora:kept:1> <lora:gone:0.5>",
        negative_prompt="",
        config={},
        stage_chain=(),
    )
    plan = SimpleNamespace(jobs=[SimpleNamespace(stage_name="txt2img")])

    def run(engine: str) -> dict:
        unused = dict.fromkeys(
            (
                "runner",
                "run_dir",
                "cancel_token",
                "survivor_telemetry",
                "learning_context",
                "client",
            )
        )
        return StageRunContext(
            njr=job,
            plan=plan,
            image_backend_id=engine,
            prompt="",
            negative_prompt="",
            adaptive_refinement_intent={},
            **unused,
        ).metadata

    assert step_warnings_of(run("forge_webui")) == [
        f"Left out for this model: LoRA gone ({NOT_ON_PC})."
    ]
    assert step_warnings_of(run("comfyui")) == []
