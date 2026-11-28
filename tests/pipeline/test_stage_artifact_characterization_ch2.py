"""CODE-HEALTH slice 2: what the executor's five "save the image and its records" steps write today.

For txt2img, img2img, ADetailer, upscale and SVD this pins every file name, manifest (key order included), sidecar,
PNG text chunk (key order included), pixel digest, returned record, error log line, no-output reason and
``provenance_incomplete`` entry, on the normal path and on each failure of the save step. The golden file was taken
from the code before the shared writer existed. Only temporary roots, timestamps and durations are normalised.

Regenerate only for an intended output change: set ``STABLENEW_UPDATE_STAGE_ARTIFACT_GOLDEN=1`` and run this file.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.pipeline.executor import Pipeline
from src.utils import StructuredLogger
from src.utils.image_metadata import build_contract_kv, write_image_metadata

GOLDEN = Path(__file__).parents[1] / "data" / "stage_artifacts_ch2.json"
UPDATE = os.environ.get("STABLENEW_UPDATE_STAGE_ARTIFACT_GOLDEN") == "1"

STAGES = ("txt2img", "img2img", "adetailer", "upscale")
FAILURES = ("save_fails", "attach_fails", "manifest_write_fails", "provenance_fails")
OPTIMIZER = {"enabled": True, "log_before_after": True, "log_bucket_assignments": True}


def _png_base64(color: tuple[int, int, int] = (10, 20, 30), size: tuple[int, int] = (8, 8)) -> str:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _info(count: int) -> dict[str, Any]:
    seeds = [101 + index for index in range(count)]
    return {
        "seed": 101,
        "subseed": 201,
        "all_seeds": seeds,
        "all_subseeds": [s + 100 for s in seeds],
    }


def _response(count: int = 1) -> dict[str, Any]:
    return {
        "images": [_png_base64((index * 40, 20, 30)) for index in range(count)],
        "info": _info(count),
    }


class _Client:
    options_write_enabled = True

    def get_current_model(self) -> str:
        return "webui-model.safetensors"

    def get_current_vae(self) -> str:
        return "webui-vae.pt"

    def upscale_image(self, **_kwargs: Any) -> dict[str, Any]:
        return {"image": _png_base64((90, 90, 90), (16, 16))}


def _pipeline(monkeypatch: pytest.MonkeyPatch, *, returned: int = 1) -> Pipeline:
    """A real Pipeline whose only fakes are the backend and the host-dependent admission checks."""

    pipeline = Pipeline(_Client(), StructuredLogger())
    pipeline._current_job_id = "job-ch2"
    pipeline._current_njr_sha256 = "a" * 64
    pipeline._current_pack_block = {"name": "pack-ch2", "prompt_number": 1, "variant": 2}
    stubs: dict[str, Any] = {
        "_assess_stage_pressure": lambda **kw: {
            "stage": kw["stage_name"],
            "status": "normal",
            "reasons": [],
        },
        "_mitigate_stage_pressure": lambda *_a, **_k: None,
        "_maybe_apply_workload_launch_policy": lambda **_k: None,
        "_ensure_runtime_admissible": lambda **_k: {
            "status": "degraded",
            "reasons": ["slow probe"],
        },
        "_check_model_drift": lambda **kw: {"type": "model_drift", "when": kw["when"]},
        "_ensure_model_and_vae": lambda *_a, **_k: None,
        "_ensure_hypernetwork": lambda *_a, **_k: None,
        "_apply_webui_defaults_once": lambda: None,
        "_global_prompt_terms": lambda _config, key: (f"frozen-{key}", "frozen"),
        "_generate_images": lambda _stage, _payload: _response(),
        "_generate_images_with_progress": lambda *_a, **_k: _response(returned),
    }
    for name, stub in stubs.items():
        monkeypatch.setattr(pipeline, name, stub)
    return pipeline


def _source_image(path: Path) -> Path:
    """An input that already carries provenance, so stage history has something to accumulate."""

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), (1, 2, 3)).save(path)
    payload = {
        "stage": "txt2img",
        "stage_history": [{"stage": "seed-stage", "model": "older.safetensors"}],
        "stage_manifest": {
            "stage": "txt2img",
            "timestamp": "20260101_000000",
            "name": "source",
            "config": {"steps": 9},
            "model": "source.safetensors",
            "vae": "source.vae",
            "seeds": {"final_seed": 7},
            "prompt": "source prompt",
            "negative_prompt": "source negative",
        },
    }
    assert write_image_metadata(
        path,
        build_contract_kv(
            payload,
            job_id="source-job",
            run_id="source-run",
            stage="txt2img",
            created_utc="2026-01-01T00:00:00",
        ),
    )
    return path


def _config(**extra: Any) -> dict[str, Any]:
    return {
        "model": "frozen-model.safetensors",
        "steps": 12,
        "cfg_scale": 6.5,
        "width": 64,
        "height": 64,
        "sampler_name": "Euler a",
        "scheduler": "karras",
        "seed": 5,
        "prompt_optimizer": OPTIMIZER,
        "adaptive_refinement": {
            "decision_bundle": {"prompt_patch": {"add_positive": ["sharp eyes"]}}
        },
        **extra,
    }


def _run_stage(pipeline: Pipeline, stage: str, root: Path, **config: Any) -> dict[str, Any] | None:
    run_dir = root / "run"
    source = _source_image(root / "inputs" / "my source.png")
    if stage == "txt2img":
        return pipeline.run_txt2img_stage(
            "a red fox",
            "blurry",
            _config(**config),
            run_dir / "txt2img",
            "shot",
            learning_sample_names=bool(config.get("learning")),
        )
    if stage == "img2img":
        return pipeline.run_img2img_stage(
            source, "a red fox", _config(**config), run_dir / "img2img", "shot"
        )
    if stage == "adetailer":
        run_dir.mkdir(parents=True, exist_ok=True)
        return pipeline.run_adetailer(
            source,
            "a red fox",
            "blurry",
            _config(adetailer_enabled=True, **config),
            run_dir,
            image_name=config.get("named"),
        )
    return pipeline.run_upscale_stage(source, _config(**config), run_dir / "upscaled", "shot")


# -- snapshot --------------------------------------------------------------------------------------------------------


def _normalise(value: Any, roots: tuple[str, ...]) -> Any:
    if isinstance(value, dict):
        return {
            key: "<MS>" if key == "stage_duration_ms" else _normalise(item, roots)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_normalise(item, roots) for item in value]
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, str):
        for root in roots:
            value = value.replace(root, "<ROOT>")
        # The fixtures hold no literal backslashes, so every one is a Windows separator.
        value = value.replace("\\", "/")
        value = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?", "<ISO>", value)
        value = re.sub(r"(?<!\d)\d{8}_\d{6}(?!\d)", "<TS>", value)
    return value


def _roots(tmp_path: Path) -> tuple[str, ...]:
    forms = {
        str(tmp_path),
        str(tmp_path.resolve()),
        tmp_path.as_posix(),
        tmp_path.resolve().as_posix(),
    }
    return tuple(sorted(forms, key=len, reverse=True))


def _png(path: Path, roots: tuple[str, ...]) -> dict[str, Any]:
    with Image.open(path) as image:
        image.load()
        chunks = dict(image.text)
        pixels = hashlib.sha256(image.tobytes()).hexdigest()[:16]
        size = [image.mode, *image.size]
    decoded: dict[str, Any] = {}
    for key, text in chunks.items():
        if key.endswith("payload_sha256"):
            payload = chunks.get("stablenew:payload", "")
            assert hashlib.sha256(payload.encode("utf-8")).hexdigest() == text
            decoded[key] = "<matches payload>"
            continue
        try:
            parsed = json.loads(text) if text[:1] in "{[" else text
        except json.JSONDecodeError:
            parsed = text
        decoded[key] = _normalise(parsed, roots)
    return {"image": size, "pixels": pixels, "chunk_order": list(chunks), "chunks": decoded}


def _files(root: Path, roots: tuple[str, ...]) -> dict[str, Any]:
    files: dict[str, Any] = {}
    for path in sorted((root / "run").rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        if path.suffix == ".json":
            text = path.read_text(encoding="utf-8")
            parsed = json.loads(text)
            files[name] = {
                "indent2_utf8": text == json.dumps(parsed, indent=2, ensure_ascii=False),
                "json": _normalise(parsed, roots),
            }
        elif path.suffix == ".png":
            files[name] = _png(path, roots) if path.stat().st_size else "<empty>"
        else:
            files[name] = _normalise(path.read_text(encoding="utf-8"), roots)
    return files


def _outcome(
    pipeline: Pipeline,
    result: dict[str, Any] | None,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    *,
    contents: str = "all",
) -> dict[str, Any]:
    """``contents``: every file ("all"), only the pictures ("pictures") or only the file names ("names")."""

    roots = _roots(tmp_path)
    files = _files(tmp_path, roots)
    logs = [
        [record.levelname, _normalise(record.getMessage(), roots)]
        for record in caplog.records
        if record.name.startswith("src.pipeline")
        and (record.levelno >= logging.ERROR or "completed:" in record.getMessage())
    ]
    return {
        "result": _normalise(result, roots),
        "files": list(files)
        if contents == "names"
        else {
            name: value
            for name, value in files.items()
            if contents == "all" or name.endswith(".png")
        },
        "logs": logs,
        "no_output_reason": _normalise(pipeline.take_no_output_reason(), roots),
        "provenance_incomplete": _normalise(pipeline._provenance_incomplete, roots),
    }


def _check(name: str, actual: dict[str, Any]) -> None:
    # Dumped as text so a changed key order is a failure too.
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
    assert json.dumps(actual, indent=1, ensure_ascii=False) == json.dumps(
        golden[name], indent=1, ensure_ascii=False
    )


@pytest.fixture(autouse=True)
def _capture(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="src.pipeline")


# -- scenarios -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("stage", STAGES)
def test_stage_writes_the_same_files_and_record(stage, tmp_path, monkeypatch, caplog) -> None:
    pipeline = _pipeline(monkeypatch)
    result = _run_stage(pipeline, stage, tmp_path)
    _check(f"{stage}/ok", _outcome(pipeline, result, tmp_path, caplog))


@pytest.mark.parametrize("stage", STAGES)
def test_an_existing_image_is_never_overwritten(stage, tmp_path, monkeypatch, caplog) -> None:
    pipeline = _pipeline(monkeypatch)
    relative = {
        "txt2img": "txt2img/shot.png",
        "img2img": "img2img/shot.png",
        "adetailer": "adetailer_my_source.png",
        "upscale": "upscaled/shot.png",
    }[stage]
    existing = tmp_path / "run" / relative
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"")
    result = _run_stage(pipeline, stage, tmp_path)
    assert existing.read_bytes() == b""
    _check(f"{stage}/collision", _outcome(pipeline, result, tmp_path, caplog, contents="names"))


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("stage", STAGES)
def test_a_failing_save_step_ends_the_same_way(
    stage, failure, tmp_path, monkeypatch, caplog
) -> None:
    pipeline = _pipeline(monkeypatch)

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError(f"{failure} for the test")

    if failure == "save_fails":
        monkeypatch.setattr("src.pipeline.executor.save_image_from_base64", lambda *_a, **_k: None)
    else:
        target = {
            "attach_fails": "_attach_manifest_artifact",
            "manifest_write_fails": "_write_manifest_file",
            "provenance_fails": "_build_image_metadata_payload",
        }[failure]
        monkeypatch.setattr(pipeline, target, _boom)
    result = _run_stage(pipeline, stage, tmp_path)
    contents = "pictures" if failure == "provenance_fails" else "names"
    _check(f"{stage}/{failure}", _outcome(pipeline, result, tmp_path, caplog, contents=contents))


@pytest.mark.parametrize(
    ("name", "returned", "config"),
    [
        ("batch_partial", 2, {"batch_size": 3}),
        ("learning_batch", 2, {"batch_size": 2, "learning": True}),
        ("learning_single", 1, {"learning": True}),
    ],
)
def test_txt2img_batches_are_named_and_recorded_the_same(
    name, returned, config, tmp_path, monkeypatch, caplog
) -> None:
    pipeline = _pipeline(monkeypatch, returned=returned)
    monkeypatch.setattr(
        "src.pipeline.learning_sample_evidence.managed_runtime_observation",
        lambda _manager: {"observed": False},
    )
    result = _run_stage(pipeline, "txt2img", tmp_path, **config)
    _check(f"txt2img/{name}", _outcome(pipeline, result, tmp_path, caplog))


def test_txt2img_keeps_going_when_one_image_of_a_batch_cannot_be_saved(
    tmp_path, monkeypatch, caplog
) -> None:
    from src.pipeline import executor

    pipeline = _pipeline(monkeypatch, returned=2)
    real_save = executor.save_image_from_base64
    monkeypatch.setattr(
        executor,
        "save_image_from_base64",
        lambda data, path, **kw: None
        if path.stem.endswith("batch0")
        else real_save(data, path, **kw),
    )
    result = _run_stage(pipeline, "txt2img", tmp_path, batch_size=2)
    _check("txt2img/first_of_batch_fails", _outcome(pipeline, result, tmp_path, caplog))


def test_upscale_img2img_mode_writes_the_same_files_and_record(
    tmp_path, monkeypatch, caplog
) -> None:
    pipeline = _pipeline(monkeypatch)
    result = _run_stage(
        pipeline, "upscale", tmp_path, upscale_mode="img2img", negative_prompt="blurry"
    )
    _check("upscale/img2img_mode", _outcome(pipeline, result, tmp_path, caplog))


@pytest.mark.parametrize(
    ("stage", "images", "config"),
    [
        ("img2img", [None], {}),
        ("adetailer", [None], {}),
        ("adetailer", [], {}),
        ("upscale", [], {"upscale_mode": "img2img"}),
    ],
    ids=["img2img-null", "adetailer-null", "adetailer-empty", "upscale-empty"],
)
def test_a_response_without_a_picture_publishes_nothing(
    stage, images, config, tmp_path, monkeypatch, caplog, request
) -> None:
    pipeline = _pipeline(monkeypatch)
    for name in ("_generate_images", "_generate_images_with_progress"):
        monkeypatch.setattr(pipeline, name, lambda *_a, **_k: {"images": list(images)})
    result = _run_stage(pipeline, stage, tmp_path, **config)
    case = request.node.callspec.id.split("-")[-1]
    _check(
        f"{stage}/{case}_payload", _outcome(pipeline, result, tmp_path, caplog, contents="names")
    )


def test_adetailer_with_a_given_name_writes_under_that_name(tmp_path, monkeypatch, caplog) -> None:
    pipeline = _pipeline(monkeypatch)
    result = _run_stage(pipeline, "adetailer", tmp_path, named="shot")
    _check("adetailer/named", _outcome(pipeline, result, tmp_path, caplog, contents="names"))


@pytest.mark.parametrize("stage", STAGES)
def test_relative_output_folders_are_recorded_the_same(
    stage, tmp_path, monkeypatch, caplog
) -> None:
    """The saved file's path is resolved, the requested one is not: the stages differ in which one they record."""

    pipeline = _pipeline(monkeypatch)
    monkeypatch.chdir(tmp_path)
    result = _run_stage(pipeline, stage, Path())
    contents = "all" if stage == "txt2img" else "names"
    _check(
        f"{stage}/relative_folders", _outcome(pipeline, result, tmp_path, caplog, contents=contents)
    )


def test_svd_returns_the_same_record(tmp_path, monkeypatch, caplog) -> None:
    from types import SimpleNamespace

    source = tmp_path / "inputs" / "source.png"
    videos = tmp_path / "run" / "svd"
    result_from_runner = SimpleNamespace(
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
        postprocess={"secondary_motion": {"summary": {"status": "applied", "policy_id": "p1"}}},
    )

    class _Runner:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def run(self, **_kwargs: Any) -> Any:
            return result_from_runner

    monkeypatch.setattr("src.video.svd_runner.SVDRunner", _Runner)
    pipeline = _pipeline(monkeypatch)
    result = pipeline.run_svd_native_stage(
        input_image_path=source, stage_config={}, output_dir=videos, job_id="job-svd-argument"
    )
    _check("svd_native/ok", _outcome(pipeline, result, tmp_path, caplog))
