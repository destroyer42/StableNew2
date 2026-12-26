"""EYE-REPAIR-PASS: the eye repair on the face pass's own fake ComfyUI (CPU only: no ComfyUI, model file or GPU)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from src.controller.runtime_state import CancellationError
from src.image_backends import comfy_eye_enlarge
from src.image_backends.comfy_eye_enlarge import FOLDER_KIND, Upscaler, find_upscaler
from src.image_backends.comfy_face_pass import FacePassError, plan_passes, require_detector_files
from src.pipeline import eye_repair
from src.pipeline.executor import Pipeline
from src.pipeline.eye_repair import FaceEyes
from src.pipeline.stages.adetailer_request import (
    ModelChoice,
    build_pass_arguments,
    resolve_prompts,
)
from tests.helpers.comfy_image_fakes import Token
from tests.image_backends import test_comfy_face_pass as face
from tests.image_backends.test_comfy_face_pass import ONE, Run, _settings

pytestmark = pytest.mark.usefixtures("isolated_cwd")

UPSCALER = "4x-UltraSharp.pth"
UPSCALE_NODES = {
    "ImageUpscaleWithModel": {"input": {"required": {}}},
    "ImageScale": {"input": {"required": {}}},
    "UpscaleModelLoader": {"input": {"required": {"model_name": [[UPSCALER]]}}},
}
LEFT = FaceEyes((100, 100, 200, 260), 0.9, ((160, 190), (240, 190)))
RIGHT = FaceEyes((600, 200, 240, 300), 0.8, ((670, 300), (770, 300)))
SIDE = FaceEyes((600, 200, 240, 300), 0.8, ((670, 300), (700, 300)))


class Client(face.Client):
    """Also answers the enlarging graph, with the square it was given at the redraw size."""

    def __init__(self) -> None:
        super().__init__()
        self.info.update(UPSCALE_NODES)

    @property
    def enlarged(self) -> list[dict[str, Any]]:
        return [p["prompt"] for p in self.payloads if "40" not in p["prompt"]]

    @property
    def redrawn(self) -> list[dict[str, Any]]:
        return [p["prompt"] for p in self.payloads if "40" in p["prompt"]]

    def download_view(self, filename: str, destination: Any, **kw: Any) -> Path:
        graph = self.payloads[-1]["prompt"]
        if "40" in graph:
            return super().download_view(filename, destination, **kw)
        square = self.pictures[graph["1"]["inputs"]["image"]]
        self.pictures["40"] = square.resize((1024, 1024))
        self.image_size = (1024, 1024)
        target = Path(super(face.Client, self).download_view(filename, destination, **kw))
        square.resize((1024, 1024)).save(target)
        return target


def _run(tmp_path: Path, *faces: FaceEyes, **kw: Any) -> Run:
    run = Run(tmp_path, client=Client(), **kw)
    seen: list[Image.Image] = []

    def find(picture: Image.Image) -> list[FaceEyes]:
        seen.append(picture.copy())
        return list(faces) if picture.size == face.SIZE else []

    run.backend._find_eyes = find  # type: ignore[method-assign]
    run.backend._find_eye_upscaler = lambda: Upscaler(UPSCALER, str(run.picture))  # type: ignore[method-assign]
    run.looked = seen  # type: ignore[attr-defined]
    return run


def _eyes(**changes: Any) -> dict[str, Any]:
    return _settings(**{"enable_face_pass": False, "enable_eye_pass": True, **changes})


def test_every_face_is_enlarged_redrawn_and_only_its_eyes_change(tmp_path: Path) -> None:
    run = _run(tmp_path, LEFT, RIGHT)
    result = run.execute(_eyes())

    assert len(run.client.enlarged) == len(run.client.redrawn) == 2
    for enlarge, redraw in zip(run.client.enlarged, run.client.redrawn, strict=True):
        assert enlarge["2"]["inputs"]["model_name"] == UPSCALER
        assert enlarge["4"]["inputs"]["upscale_method"] == "lanczos"
        assert (enlarge["4"]["inputs"]["width"], enlarge["4"]["inputs"]["height"]) == (1024, 1024)
        assert redraw["4"]["inputs"]["text"] == eye_repair.DEFAULT_PROMPT
        assert redraw["5"]["inputs"]["text"] == eye_repair.DEFAULT_NEGATIVE
        sampler = redraw["7"]["inputs"]
        assert (sampler["steps"], sampler["cfg"]) == (14, 5.5)
        assert (sampler["sampler_name"], sampler["scheduler"]) == ("dpmpp_2m", "karras")
        assert 7 <= sampler["steps"] - sampler["start_at_step"] <= 8
        assert not any("Lora" in node["class_type"] for node in redraw.values())

    record = result.raw_result["comfy_facepass"]
    assert record["eye_enlarge"]["upscaler"] == UPSCALER
    (entry,) = record["passes"]
    with Image.open(result.output_paths[0]) as image, Image.open(run.picture) as original:
        changed = (np.asarray(image) != np.asarray(original)).any(axis=2)
    allowed = np.zeros_like(changed)
    for mask, eyes in zip(entry["masks"], (LEFT, RIGHT), strict=True):
        left, top, right, bottom = mask["eye_box"]
        edge = mask["mask_blur"] * 3
        allowed[top - edge : bottom + edge, left - edge : right + edge] = True
        x, y = (int(value) for value in eyes.centre)
        assert changed[y - 5 : y + 5, x - 5 : x + 5].all()
    assert not (changed & ~allowed).any()
    assert run.picture.read_bytes() == run.before and run.manager.stops == 1


def test_it_runs_after_the_face_pass_on_the_new_face(tmp_path: Path) -> None:
    run = _run(tmp_path, LEFT, face=ONE)
    result = run.execute(_settings(enable_eye_pass=True))
    passes = result.raw_result["comfy_facepass"]["passes"]
    assert [entry["label"] for entry in passes] == ["face", "eyes"]
    with Image.open(run.picture) as original:
        assert (np.asarray(run.looked[0]) != np.asarray(original)).any()  # type: ignore[attr-defined]


@pytest.mark.parametrize("off", [{}, {"enable_eye_pass": False}])
def test_off_sends_what_it_sent_before(tmp_path: Path, off: dict[str, Any]) -> None:
    run = _run(tmp_path, LEFT, face=ONE)
    run.execute(_settings(adetailer_eyes_prompt="unused", adetailer_eyes_denoise=0.9, **off))
    (tmp_path / "plain").mkdir()
    plain = Run(tmp_path / "plain", client=Client(), face=ONE)
    plain.execute(_settings())
    strip = [
        [
            {key: value for key, value in node["inputs"].items() if key != "filename_prefix"}
            for node in payload["prompt"].values()
        ]
        for client in (run.client, plain.client)
        for payload in client.payloads
    ]
    assert len(strip) == 2 and strip[0] == strip[1]
    assert run.looked == []  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("faces", "why"),
    [((), "no eyes found"), ((SIDE,), eye_repair.SIDE_VIEW)],
    ids=["no eyes", "side view"],
)
def test_the_picture_is_kept_and_the_result_says_why(
    tmp_path: Path, faces: tuple, why: str
) -> None:
    run = _run(tmp_path, *faces)
    result = run.execute(_eyes())
    assert result.raw_result["skipped"] is True and why in result.raw_result["skip_reason"]
    assert Path(result.primary_path) == run.picture and run.client.payloads == []
    run.assert_nothing_published()


def test_a_face_that_was_left_alone_is_named_beside_the_repaired_one(tmp_path: Path) -> None:
    run = _run(tmp_path, LEFT, SIDE)
    result = run.execute(_eyes())
    (entry,) = result.raw_result["comfy_facepass"]["passes"]
    assert len(entry["masks"]) == 1 and "1 of 2 faces" in entry["note"]
    detection = result.raw_result["adetailer_effectiveness"]["detection"]["eyes"]
    assert detection["count"] == 2 and "side view" in detection["reason"]


def test_a_cancel_while_enlarging_queues_no_redraw(tmp_path: Path) -> None:
    token = Token()
    run = _run(tmp_path, LEFT)
    download = run.client.download_view

    def cancel_after(*args: Any, **kw: Any) -> Path:
        token.cancelled = True
        return download(*args, **kw)

    run.client.download_view = cancel_after  # type: ignore[method-assign]
    with pytest.raises(CancellationError):
        run.execute(_eyes(), cancel_token=token)
    assert len(run.client.payloads) == 1 and run.manager.stops == 1
    run.assert_nothing_published()


def test_a_missing_upscaler_stops_the_job_before_comfyui_starts(tmp_path: Path) -> None:
    run = _run(tmp_path, LEFT)
    run.backend._find_eye_upscaler = lambda: find_upscaler(lambda: {FOLDER_KIND: [tmp_path]})  # type: ignore[method-assign]
    with pytest.raises(Exception, match="4x-UltraSharp.*does not download"):
        run.execute(_eyes())
    assert run.manager.starts == 0
    run.assert_nothing_published()


def test_the_upscaler_is_found_by_its_bytes_under_any_of_its_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "models" / "sub"
    folder.mkdir(parents=True)
    file = folder / "4x_UltraSharp.pth"
    file.write_bytes(b"weights")
    folders = lambda: {FOLDER_KIND: [tmp_path / "gone", tmp_path / "models"]}  # noqa: E731
    with pytest.raises(FacePassError):  # the name alone is not enough
        find_upscaler(folders)
    digest = hashlib.sha256(b"weights").hexdigest()
    monkeypatch.setattr(comfy_eye_enlarge, "UPSCALER_SHA256", digest)
    assert find_upscaler(folders) == Upscaler("sub/4x_UltraSharp.pth", str(file))
    monkeypatch.setattr(comfy_eye_enlarge, "_folders", lambda: {FOLDER_KIND: [tmp_path / "gone"]})
    with pytest.raises(FacePassError, match="4x-UltraSharp"):
        require_detector_files({"enable_eye_pass": True, "enable_face_pass": False})


def test_another_model_family_is_refused_without_naming_forge() -> None:
    from src.image_backends.comfy_klein_face_pass import KleinPassRules
    from src.image_backends.comfy_klein_profile import KLEIN_COMFY_FACE_PASS_PROFILE

    config = _eyes()
    pipeline = Pipeline(Mock(), Mock())
    prompts = resolve_prompts(pipeline, config, "a prompt", "")
    choice = ModelChoice(None, None, True, False)
    with pytest.raises(FacePassError, match=eye_repair.NOT_SDXL) as refused:
        plan_passes(
            prompts,
            build_pass_arguments(prompts, choice, 1024, 1024),
            rules=KleinPassRules(KLEIN_COMFY_FACE_PASS_PROFILE),
        )
    assert "Forge" not in str(refused.value)
