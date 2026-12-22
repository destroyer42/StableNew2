"""AUDIT-29C: what ``run_adetailer`` and its stage wrapper send, write, log and call, and in which order.

Taken from the code before the two functions moved out of ``executor.py`` and were split. Every scenario records the
order of the calls to the backend, the status sink, the admission checks and the artifact writer, the exact request, the
returned record, every file written and every log line. It runs on the slice 2 harness; only temporary roots, timestamps,
durations and picture data are normalised.

Regenerate only for an intended output change: set ``STABLENEW_UPDATE_ADETAILER_GOLDEN=1`` and run this file.
"""

from __future__ import annotations

import base64
import copy
import json
import logging
import os
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.controller.runtime_state import CancellationError
from src.pipeline.adetailer_checkpoint import CHECKPOINT_SELECTION_KEY
from src.pipeline.adetailer_localized import EXECUTION_MODE_KEY, LOCALIZED_ONLY
from src.pipeline.executor import Pipeline
from tests.pipeline.test_adetailer_localized_240b import mask, repainted, respond
from tests.pipeline.test_stage_artifact_characterization_ch2 import (
    _config,
    _normalise,
    _outcome,
    _pipeline,
    _response,
    _roots,
    _source_image,
)
from tests.pipeline.test_stage_payload_characterization_audit29b import _digest_pictures

GOLDEN = Path(__file__).parents[1] / "data" / "adetailer_audit29c.json"
UPDATE = os.environ.get("STABLENEW_UPDATE_ADETAILER_GOLDEN") == "1"

#: The ``Pipeline`` methods whose order is recorded. ``_generate_images_with_progress`` is recorded with its request.
_ORDERED = (
    "_ensure_not_cancelled",
    "_emit_stage_start",
    "_load_image_base64",
    "_admit_stage",
    "_ensure_model_and_vae",
    "_run_prompt_optimizer",
    "_apply_prompt_stage_policy",
    "_check_model_drift",
    "_extract_generation_info",
    "_default_stage_image_name",
    "_build_seed_metadata",
    "_attach_prompt_patch_provenance",
    "_note_no_output",
    "_artifact_writer",
    "_build_image_metadata_builder",
    "_attach_manifest_artifact",
    "_write_manifest_file",
)

LOCALIZED = {
    EXECUTION_MODE_KEY: LOCALIZED_ONLY,
    "ad_mask_blur": 0,
    "ad_hands_mask_blur": 0,
}


@pytest.fixture(autouse=True)
def _environment(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch):
    caplog.set_level(logging.DEBUG, logger="src.pipeline.executor")
    for name in (
        "STABLENEW_ADETAILER_EXPERIMENT_DISABLE_REQUEST_PINNING",
        "STABLENEW_ADETAILER_REQUEST_LOCAL_PINNING",
        "STABLENEW_ADETAILER_EXPERIMENT_LEGACY_SAFE_PAYLOAD",
    ):
        monkeypatch.delenv(name, raising=False)


class _Recorder:
    """A pipeline on the fake backend, with every ordered call written down."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, reply: Any = None) -> None:
        self.monkeypatch = monkeypatch
        self.pipeline: Pipeline = _pipeline(monkeypatch)
        self.calls: list[Any] = []
        self.reply = reply if reply is not None else (lambda _payload: _response())
        for name in _ORDERED:
            self._wrap(self.pipeline, name)
        for name in ("get_current_model", "get_current_vae"):
            self._wrap(self.pipeline.client, name)
        self._wrap(self.pipeline._image_performance, "begin_finalization")
        monkeypatch.setattr(self.pipeline, "_generate_images_with_progress", self._generate)

    def _wrap(self, owner: Any, name: str) -> None:
        original = getattr(owner, name)

        def recorded(*args: Any, **kwargs: Any) -> Any:
            note: list[Any] = [name]
            if name in ("_ensure_not_cancelled", "_note_no_output", "_emit_stage_start"):
                note += [str(item) for item in args if isinstance(item, str)]
                note += [f"{key}={value}" for key, value in kwargs.items()]
            elif name == "_admit_stage":
                note += [list(args), dict(kwargs)]
            elif name == "_ensure_model_and_vae":
                note += list(args)
            elif name == "_check_model_drift":
                note.append(dict(kwargs))
            self.calls.append(note)
            return original(*args, **kwargs)

        self.monkeypatch.setattr(owner, name, recorded)

    def _generate(self, stage: str, payload: dict[str, Any], **kwargs: Any) -> Any:
        progress = kwargs.pop("progress_callback")
        kwargs.pop("cancel_token")
        self.calls.append(["request", stage, copy.deepcopy(payload), kwargs])
        progress(10.0, None)
        progress(55.0, 7.9, 3, 14)
        return self.reply(payload)


def _run(
    recorder: _Recorder,
    root: Path,
    *,
    source: Callable[[Path], Path] = _source_image,
    stage: bool = False,
    prompts: tuple[Any, Any] = ("a red fox", "blurry"),
    image_name: str | None = None,
    cancel_token: Any = None,
    config: dict[str, Any] | None = None,
    raw_config: dict[str, Any] | None = None,
) -> Any:
    run_dir = root / "run"
    picture = source(root / "inputs" / "my source.png")
    settings = raw_config if raw_config is not None else _config(adetailer_enabled=True)
    settings = {**settings, **(config or {})}
    settings = {key: value for key, value in settings.items() if value is not _ABSENT}
    try:
        if stage:
            return recorder.pipeline.run_adetailer_stage(
                picture,
                settings,
                run_dir,
                image_name or "shot",
                *prompts,
                cancel_token=cancel_token,
            )
        run_dir.mkdir(parents=True, exist_ok=True)
        return recorder.pipeline.run_adetailer(
            picture,
            *prompts,
            settings,
            run_dir,
            image_name=image_name,
            cancel_token=cancel_token,
        )
    except Exception as exc:  # noqa: BLE001 - the way a scenario fails is part of its record
        cause = exc.__cause__
        return {
            "raised": type(exc).__name__,
            "message": str(exc),
            "cause": f"{type(cause).__name__}: {cause}" if cause else None,
        }


_ABSENT = object()
#: Scenarios that keep the content of every written file; the others keep the names (the result holds the manifest).
_FULL_FILES = {
    "request/face_only_defaults",
    "request/face_and_hands",
    "reply/healthy_and_named",
    "localized/both_refined",
}


def _check(name: str, recorder: _Recorder, result: Any, tmp_path: Path, caplog: Any) -> None:
    roots = _roots(tmp_path)
    contents = "all" if name in _FULL_FILES else "names"
    outcome = _outcome(recorder.pipeline, result, tmp_path, caplog, contents=contents)
    outcome["logs"] = [
        [record.levelname, _normalise(record.getMessage(), roots)]
        for record in caplog.records
        if record.name == "src.pipeline.executor"
    ]
    actual = json.loads(
        json.dumps(
            {"calls": _normalise(_digest_pictures(recorder.calls), roots), "outcome": outcome}
        )
    )
    golden: dict[str, Any] = (
        json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
    )
    if UPDATE:
        golden[name] = actual
        # One line per scenario: the assertion below shows a readable difference, and the file stays small.
        lines = [
            f"{json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}"
            for key, value in sorted(golden.items())
        ]
        GOLDEN.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8", newline="\n")
        return
    assert name in golden, f"no golden record for {name}"
    # Dumped as text so a changed key order is a failure too.
    assert json.dumps(actual, indent=1, ensure_ascii=False) == json.dumps(
        golden[name], indent=1, ensure_ascii=False
    )


# -- requests --------------------------------------------------------------------------------------------------------

REQUESTS: dict[str, dict[str, Any]] = {
    "face_only_defaults": {},
    "face_and_hands": {"enable_hands_pass": True},
    "hands_only_by_old_key": {"enable_face_pass": False, "ad_hands_enabled": True},
    "no_adaptive_refinement": {"adaptive_refinement": {}},
    "zimage_locked_shift": {"distilled_cfg_scale": 9, "scheduler": "Simple"},
    "scheduler_inherited": {"scheduler": "inherit", "adetailer_scheduler": "Karras"},
    "scheduler_absent": {"scheduler": None, "adetailer_scheduler": "use sampler default"},
    "face_mask_minimum_given": {"ad_mask_min_ratio": 0.004, "ad_mask_max_ratio": 0.6},
    "inpaint_sizes": {
        "enable_hands_pass": True,
        "ad_use_inpaint_width_height": True,
        "ad_inpaint_width": 1024,
        "ad_inpaint_height": 768,
        "ad_hands_use_inpaint_width_height": True,
        "ad_hands_inpaint_width": "not a number",
        "ad_hands_inpaint_height": 512,
    },
    "own_prompts": {
        "adetailer_prompt": "a very detailed face, " * 5,
        "adetailer_negative_prompt": "smudged, " * 12,
        "adetailer_hands_prompt": "steady hands",
        "adetailer_hands_negative_prompt": "six fingers",
        "enable_hands_pass": True,
    },
    "profile_blank_prompts": {
        "face_mode": "single",
        "adetailer_prompt": "",
        "adetailer_negative_prompt": "",
        "adaptive_refinement": {},
    },
    "profile_patched_prompts": {
        "face_mode": "multiple",
        "adaptive_refinement": {
            "decision_bundle": {
                "prompt_patch": {"add_positive": ["sharp eyes"], "add_negative": ["soft eyes"]}
            }
        },
    },
    "every_face_setting": {
        "adetailer_model": "face_yolov8s.pt",
        "adetailer_confidence": 0.41,
        "ad_mask_filter_method": "Confidence",
        "ad_mask_k_largest": 2,
        "ad_dilate_erode": 8,
        "ad_mask_blur": 3,
        "ad_mask_merge_invert": "Merge",
        "ad_inpaint_only_masked": False,
        "adetailer_padding": 48,
        "adetailer_steps": 9,
        "adetailer_cfg": 3.5,
        "adetailer_denoise": 0.21,
        "adetailer_sampler": "Euler",
    },
    "every_hands_setting": {
        "enable_hands_pass": True,
        "adetailer_hands_model": "hand_yolov8s.pt",
        "adetailer_hands_confidence": 0.52,
        "ad_hands_mask_filter_method": "Confidence",
        "ad_hands_mask_k": 4,
        "ad_hands_mask_min_ratio": 0.01,
        "ad_hands_mask_max_ratio": 0.5,
        "ad_hands_dilate_erode": 2,
        "ad_hands_mask_blur": 7,
        "ad_hands_mask_merge_invert": "Merge",
        "ad_hands_inpaint_only_masked": False,
        "ad_hands_padding": 24,
        "adetailer_hands_steps": 11,
        "adetailer_hands_cfg": 4.0,
        "adetailer_hands_denoise": 0.19,
        "adetailer_hands_sampler": "Euler",
        "adetailer_hands_scheduler": "Karras",
    },
    "vae_from_config": {"vae": "own.vae.pt"},
    "vae_from_sd_vae": {"sd_vae": "second.vae.pt"},
    "vae_from_vae_name": {"vae_name": "third.vae.pt"},
    "model_from_checkpoint_key": {"model": "", "sd_model_checkpoint": "other.safetensors"},
    "model_from_the_client": {"model": None},
    "detector_named_as_model": {"model": "face_yolov8n.pt"},
}


@pytest.mark.parametrize("name", REQUESTS)
def test_request_and_records(name, tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch)
    result = _run(recorder, tmp_path, config=REQUESTS[name])
    assert [call[0] for call in recorder.calls].count("request") == 1
    _check(f"request/{name}", recorder, result, tmp_path, caplog)


@pytest.mark.parametrize(
    ("name", "config"),
    [
        ("model_and_vae", {"vae": "own.vae.pt"}),
        ("model_only", {}),
        ("vae_only", {"model": None, "vae": "own.vae.pt"}),
        ("neither", {"model": None}),
        ("localized", {**LOCALIZED, "vae": "own.vae.pt", "distilled_cfg_scale": 9.0}),
    ],
)
def test_request_local_pinning(name, config, tmp_path, monkeypatch, caplog) -> None:
    monkeypatch.setenv("STABLENEW_ADETAILER_REQUEST_LOCAL_PINNING", "1")
    recorder = _Recorder(monkeypatch, _localized_reply(face=1))
    result = _run(recorder, tmp_path, config=config)
    _check(f"pinning/{name}", recorder, result, tmp_path, caplog)


def test_legacy_safe_payload(tmp_path, monkeypatch, caplog) -> None:
    monkeypatch.setenv("STABLENEW_ADETAILER_EXPERIMENT_LEGACY_SAFE_PAYLOAD", "1")
    recorder = _Recorder(monkeypatch)
    result = _run(recorder, tmp_path, config=REQUESTS["inpaint_sizes"])
    _check("legacy_safe_payload", recorder, result, tmp_path, caplog)


# -- nothing sent ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "config"),
    [
        ("disabled", {"adetailer_enabled": False}),
        ("both_passes_off", {"enable_face_pass": False}),
        ("schema_rejects_a_pass", {"adetailer_confidence": 5.0}),
        ("unknown_mode", {EXECUTION_MODE_KEY: "whole_image_fast"}),
        ("localized_inversion", {**LOCALIZED, "ad_mask_merge_invert": "Merge and Invert"}),
    ],
)
def test_nothing_is_sent(name, config, tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch)
    result = _run(recorder, tmp_path, config=config)
    assert "request" not in [call[0] for call in recorder.calls]
    _check(f"not_sent/{name}", recorder, result, tmp_path, caplog)


def test_an_input_that_cannot_be_loaded_ends_the_stage(tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch)
    result = _run(recorder, tmp_path, source=lambda path: path)
    _check("not_sent/missing_input", recorder, result, tmp_path, caplog)


@pytest.mark.parametrize(
    ("name", "config"),
    [("configured", {"width": 640, "height": "832"}), ("fallback", {"width": "x", "height": None})],
)
def test_an_input_whose_size_cannot_be_read_uses_the_configured_size(
    name, config, tmp_path, monkeypatch, caplog
) -> None:
    def _not_a_picture(path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a picture")
        return path

    recorder = _Recorder(monkeypatch)
    monkeypatch.setattr(recorder.pipeline, "_load_image_base64", lambda _path: "bytes")
    result = _run(recorder, tmp_path, source=_not_a_picture, config=config)
    assert result["path"]
    _check(f"unreadable_size/{name}", recorder, result, tmp_path, caplog)


# -- replies ---------------------------------------------------------------------------------------------------------


def _raise(_payload: Any) -> Any:
    raise ValueError("the backend broke")


REPLIES: dict[str, Callable[[Any], Any]] = {
    "request_raises": _raise,
    "none": lambda _payload: None,
    "no_images_key": lambda _payload: {"info": {}},
    "empty_images": lambda _payload: {"images": [], "info": {}},
    "images_not_a_list": lambda _payload: {"images": "text", "info": {}},
}


@pytest.mark.parametrize("name", REPLIES)
@pytest.mark.parametrize("stage", [False, True], ids=["direct", "stage"])
def test_replies_without_a_picture(name, stage, tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch, REPLIES[name])
    result = _run(recorder, tmp_path, stage=stage)
    _check(f"reply/{name}/{'stage' if stage else 'direct'}", recorder, result, tmp_path, caplog)


def test_a_picture_that_cannot_be_saved(tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch)
    monkeypatch.setattr("src.pipeline.executor.save_image_from_base64", lambda *_a, **_k: None)
    result = _run(recorder, tmp_path)
    _check("reply/not_saved", recorder, result, tmp_path, caplog)


def test_failing_evidence_never_fails_the_stage(tmp_path, monkeypatch, caplog) -> None:
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("no evidence for the test")

    monkeypatch.setattr("src.pipeline.adetailer_effectiveness.compare_images", _boom)
    recorder = _Recorder(monkeypatch)
    result = _run(recorder, tmp_path)
    assert result["path"]
    _check("reply/evidence_fails", recorder, result, tmp_path, caplog)


def test_a_healthy_runtime_adds_no_warning(tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch)
    monkeypatch.setattr(
        recorder.pipeline, "_ensure_runtime_admissible", lambda **_k: {"status": "healthy"}
    )
    monkeypatch.setattr(recorder.pipeline, "_check_model_drift", lambda **_k: None)
    result = _run(recorder, tmp_path, image_name="named shot")
    _check("reply/healthy_and_named", recorder, result, tmp_path, caplog)


class _Progress:
    def __init__(self) -> None:
        self.reports: list[Any] = []

    def report_progress(self, *args: Any) -> None:
        self.reports.append(list(args))


def test_progress_reaches_the_controller(tmp_path, monkeypatch) -> None:
    recorder = _Recorder(monkeypatch)
    progress = _Progress()
    monkeypatch.setattr(recorder.pipeline, "progress_controller", progress)
    _run(recorder, tmp_path)
    assert [item for item in progress.reports if item[1] in (10.0, 55.0)] == [
        ["adetailer", 10.0, "ETA: --"],
        ["adetailer", 55.0, "Step 3/14, ETA: 7s"],
    ]


# -- localized-only --------------------------------------------------------------------------------------------------


def _localized_reply(
    *, face: int = 0, hands: int = 0, sampled: bool | None = None, **changes: Any
) -> Callable[[Any], Any]:
    """The companion's reply for this many masks per pass, in the form the client hands it over."""

    def reply(payload: dict[str, Any]) -> dict[str, Any]:
        if "passes" not in payload:
            return _response()
        with Image.open(BytesIO(base64.b64decode(payload["image"]))) as opened:
            original = opened.convert("RGB")
        counts = {"face": face, "hands": hands}
        masks = {
            label: [mask((1 + 5 * i, 2, 3 + 5 * i, 6), size=original.size) for i in range(count)]
            for label, count in counts.items()
        }
        passes = tuple((entry["label"], entry["args"]) for entry in payload["passes"])
        evidence = respond(
            original, masks, passes=passes, sampled=sampled, generated=repainted(original)
        )
        evidence.update(changes)
        image = evidence.pop("image")
        return {
            "images": [image] if image else [],
            "info": {"seed": 11, "subseed": 12, "stablenew_localized": evidence},
        }

    return reply


@pytest.mark.parametrize(
    ("name", "reply", "config"),
    [
        ("face_refined", _localized_reply(face=1), {}),
        ("both_refined", _localized_reply(face=2, hands=1), {"enable_hands_pass": True}),
        ("no_mask", _localized_reply(), {"enable_hands_pass": True}),
        ("no_mask_no_adaptive", _localized_reply(), {"adaptive_refinement": {}}),
        ("masks_not_sampled", _localized_reply(face=1, sampled=False), {}),
        ("wrong_schema", _localized_reply(face=1, schema="other/1"), {}),
        ("no_evidence", lambda _payload: _response(), {}),
        ("info_not_a_dict", lambda _payload: {"images": [], "info": "text"}, {}),
        ("none", lambda _payload: None, {}),
    ],
)
def test_localized_only(name, reply, config, tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch, reply)
    result = _run(recorder, tmp_path, config={**LOCALIZED, **config})
    _check(f"localized/{name}", recorder, result, tmp_path, caplog)


def test_a_written_localized_picture_that_differs_is_removed(tmp_path, monkeypatch, caplog) -> None:
    from src.pipeline import executor

    real = executor.save_image_from_base64

    def _save_and_spoil(*args: Any, **kwargs: Any) -> Any:
        written = real(*args, **kwargs)
        path = written if isinstance(written, Path) else Path(args[1])
        with Image.open(path) as opened:
            size = opened.size
        Image.new("RGB", size, (250, 0, 250)).save(path)
        return written

    monkeypatch.setattr("src.pipeline.executor.save_image_from_base64", _save_and_spoil)
    recorder = _Recorder(monkeypatch, _localized_reply(face=1))
    result = _run(recorder, tmp_path, config=LOCALIZED)
    assert result["raised"] == "PipelineStageError"
    assert not list((tmp_path / "run").glob("*.png"))
    _check("localized/spoiled_on_disk", recorder, result, tmp_path, caplog)


# -- the stage wrapper, its trace and cancellation -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "reply", "extra"),
    [
        ("ok", None, {}),
        ("no_prompts", None, {"prompts": (None, None)}),
        (
            "own_prompts",
            None,
            {"config": {"adetailer_prompt": " a face ", "adetailer_negative_prompt": " noise "}},
        ),
        ("own_pipeline_block", None, {"config": {"pipeline": {"x": 1}}}),
        ("no_optimizer_block", None, {"config": {"prompt_optimizer": _ABSENT}}),
        ("empty_config", None, {"raw_config": {}}),
        (
            "selected_checkpoint",
            None,
            {"config": {CHECKPOINT_SELECTION_KEY: {"mode": "inherit"}}},
        ),
        ("bad_checkpoint_choice", None, {"config": {CHECKPOINT_SELECTION_KEY: "other"}}),
        ("unknown_mode", None, {"config": {EXECUTION_MODE_KEY: "whole_image_fast"}}),
        ("no_model", None, {"config": {"model": None}}),
        ("both_passes_off", None, {"config": {"enable_face_pass": False}}),
        ("localized", _localized_reply(face=1), {"config": LOCALIZED}),
        ("localized_no_mask", _localized_reply(), {"config": LOCALIZED}),
        ("localized_unverified", _localized_reply(schema="other/1"), {"config": LOCALIZED}),
    ],
)
def test_stage_wrapper_and_trace(name, reply, extra, tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch, reply)
    traces: list[Any] = []
    trace = recorder.pipeline._image_performance
    finish = trace.finish_stage

    def _finish(measurement: Any, **kwargs: Any) -> None:
        facts = {
            key: getattr(measurement, key)
            for key in ("stage", "checkpoint", "mode", "passes", "mask_count", "passthrough")
        }
        traces.append(copy.deepcopy({**facts, "outcome": kwargs["outcome"]}))
        finish(measurement, **kwargs)

    monkeypatch.setattr(trace, "finish_stage", _finish)
    result = _run(recorder, tmp_path, stage=True, **extra)
    recorder.calls.append(["trace", traces])
    recorder.calls.append(["remembered", recorder.pipeline._last_adetailer_result == result])
    _check(f"stage/{name}", recorder, result, tmp_path, caplog)


@pytest.mark.parametrize("stage", [False, True], ids=["direct", "stage"])
@pytest.mark.parametrize(
    "when", ["adetailer stage start", "adetailer start", "adetailer post-call"]
)
def test_cancelling(when, stage, tmp_path, monkeypatch, caplog) -> None:
    recorder = _Recorder(monkeypatch)
    recorded = recorder.pipeline._ensure_not_cancelled

    def _cancel(token: Any, context: str) -> None:
        recorded(token, context)
        if context == when:
            raise CancellationError(f"cancelled at {context}")

    monkeypatch.setattr(recorder.pipeline, "_ensure_not_cancelled", _cancel)
    result = _run(recorder, tmp_path, stage=stage)
    label = f"cancel/{when.replace(' ', '_')}/{'stage' if stage else 'direct'}"
    _check(label, recorder, result, tmp_path, caplog)
