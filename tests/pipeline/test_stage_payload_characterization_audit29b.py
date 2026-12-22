"""AUDIT-29B: what the txt2img, img2img, upscale and SVD stages send to the backend and write.

Taken from the code before the four stage bodies moved out of ``executor.py``. It records the exact request each stage
hands to the fake client (or the SVD runner), the returned record and every file written, on the slice 2 harness. Only
temporary roots, timestamps, durations and base64 picture data are normalised.

Regenerate only for an intended output change: set ``STABLENEW_UPDATE_STAGE_PAYLOAD_GOLDEN=1`` and run this file.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from tests.pipeline.test_stage_artifact_characterization_ch2 import (
    _normalise,
    _outcome,
    _pipeline,
    _png_base64,
    _response,
    _roots,
    _run_stage,
)

GOLDEN = Path(__file__).parents[1] / "data" / "stage_payloads_audit29b.json"
UPDATE = os.environ.get("STABLENEW_UPDATE_STAGE_PAYLOAD_GOLDEN") == "1"
#: SVD settings filled from whatever model files the machine has.
_LOCAL_FILES = {
    "codeformer_weight_path",
    "gfpgan_weight_path",
    "facelib_model_root",
    "model_path",
}


@pytest.fixture(autouse=True)
def _capture(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="src.pipeline")


def _digest_pictures(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "<found on this machine>" if key in _LOCAL_FILES else _digest_pictures(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_digest_pictures(item) for item in value]
    if isinstance(value, str) and value.startswith("iVBOR"):
        # The pixels, not the file: PNG compression differs between platforms.
        with Image.open(io.BytesIO(base64.b64decode(value))) as picture:
            facts = f"{picture.mode} {picture.size}".encode() + picture.tobytes()
        return "<PNG " + hashlib.sha256(facts).hexdigest()[:16] + ">"
    return value


def _check(name: str, sent: list[Any], outcome: dict[str, Any], tmp_path: Path) -> None:
    actual = {"sent": _normalise(_digest_pictures(sent), _roots(tmp_path)), "outcome": outcome}
    golden: dict[str, Any] = (
        json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
    )
    if UPDATE:
        golden[name] = actual
        GOLDEN.write_text(
            json.dumps(dict(sorted(golden.items())), indent=1, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return
    assert name in golden, f"no golden record for {name}"
    # Dumped as text so a changed key order is a failure too.
    assert json.dumps(actual, indent=1, ensure_ascii=False) == json.dumps(
        golden[name], indent=1, ensure_ascii=False
    )


@pytest.mark.parametrize(
    ("name", "stage", "config"),
    [
        ("txt2img", "txt2img", {}),
        ("img2img", "img2img", {}),
        ("upscale", "upscale", {}),
        ("upscale_img2img_mode", "upscale", {"upscale_mode": "img2img"}),
    ],
)
def test_stage_sends_the_same_request_and_writes_the_same_artifacts(
    name, stage, config, tmp_path, monkeypatch, caplog
) -> None:
    pipeline = _pipeline(monkeypatch)
    sent: list[Any] = []

    def _record_generate(sent_stage: str, payload: dict[str, Any], *args: Any, **kwargs: Any):
        sent.append(
            {
                "stage": sent_stage,
                "payload": copy.deepcopy(payload),
                "extra_args": len(args),
                "extra_kwargs": sorted(kwargs),
            }
        )
        return _response()

    def _record_upscale(**kwargs: Any) -> dict[str, Any]:
        sent.append({"upscale_image": copy.deepcopy(kwargs)})
        return {"image": _png_base64((90, 90, 90), (16, 16))}

    for method in ("_generate_images", "_generate_images_with_progress"):
        monkeypatch.setattr(pipeline, method, _record_generate)
    monkeypatch.setattr(pipeline.client, "upscale_image", _record_upscale)

    result = _run_stage(pipeline, stage, tmp_path, **config)

    assert len(sent) == 1
    _check(name, sent, _outcome(pipeline, result, tmp_path, caplog), tmp_path)


def test_svd_hands_the_runner_the_same_request(tmp_path, monkeypatch, caplog) -> None:
    source = tmp_path / "inputs" / "source.png"
    videos = tmp_path / "run" / "svd"
    sent: list[Any] = []

    class _Runner:
        def __init__(self, **kwargs: Any) -> None:
            sent.append({"output_root": kwargs["output_root"], "init": sorted(kwargs)})

        def run(self, **kwargs: Any) -> Any:
            config = kwargs.pop("config")
            sent.append({"config": config.to_dict(), **kwargs})
            videos.mkdir(parents=True, exist_ok=True)
            (videos / "clip.json").write_text("{}", encoding="utf-8")
            return SimpleNamespace(
                video_path=videos / "clip.mp4",
                gif_path=None,
                frame_paths=[videos / "frame_000.png"],
                frame_count=25,
                fps=7,
                thumbnail_path=videos / "preview.png",
                metadata_path=videos / "clip.json",
                source_image_path=source,
                seed=123,
                model_id="svd-xt",
                preprocess=SimpleNamespace(
                    source_path=source,
                    prepared_path=videos / "prepared.png",
                    original_width=64,
                    original_height=64,
                    target_width=1024,
                    target_height=576,
                    resize_mode="center_crop",
                    was_resized=True,
                    was_padded=False,
                    was_cropped=True,
                ),
                postprocess=None,
            )

    monkeypatch.setattr("src.video.svd_runner.SVDRunner", _Runner)
    pipeline = _pipeline(monkeypatch)
    result = pipeline.run_svd_native_stage(
        input_image_path=source,
        stage_config={},
        output_dir=videos,
        job_id="job-svd",
        context_metadata={"prompt": "a red fox"},
    )

    _check("svd_native", sent, _outcome(pipeline, result, tmp_path, caplog), tmp_path)
