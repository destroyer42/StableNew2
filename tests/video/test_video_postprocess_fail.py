"""VIDEO-POSTPROCESS-FAIL: a step that fails after the clip was written does not fail the job."""

# ruff: noqa: F811 - the imported fixture is named again as a test argument
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.controller.runtime_state import CancellationError
from src.gui.job_history_panel_v2 import JobHistoryPanelV2
from src.video import after_clip
from src.video.after_clip import clip_is_usable, retry_file_in_use, step_warnings_of
from src.video.clip_finishing import LOOP_PING_PONG
from src.video.svd_errors import SVDExportError
from tests.video.test_video13a_finishing import (
    BACKEND,
    STAGE,
    WAN_ID,
    _PassComfy,
    _run,
    _stage_config,
    backend_fakes,  # noqa: F401,F811 - fixture
)

RIFE = {"interpolation": {"enabled": True, "multiplier": 2}}
TRIM = {"finishing": {"loop_mode": LOOP_PING_PONG}}


@pytest.fixture(autouse=True)
def _quick(monkeypatch) -> None:
    monkeypatch.setattr(after_clip, "FILE_IN_USE_FIRST_WAIT_SECONDS", 0.0)


@pytest.fixture
def usable(monkeypatch) -> None:
    """The fake clips are not real video, so the decode check is answered here."""

    monkeypatch.setattr(f"{STAGE}.clip_is_usable", lambda path: Path(path).is_file())


def _failing(exc: BaseException, calls: list[int] | None = None, times: int = 10**6):
    def fail(*_args, **_kwargs):
        if calls is not None:
            calls.append(1)
        if calls is None or len(calls) <= times:
            raise exc
        raise SVDExportError("tried once more than expected to succeed")

    return fail


def _assert_kept(result, manifest, tmp_path: Path, warning: str) -> None:
    """The native clip is the job's recorded output, in the job's run folder under its job id."""

    native = tmp_path / "run" / f"{WAN_ID}_job-1.mp4"
    assert result.primary_path == str(native) and native.is_file()
    assert result.to_variant_payload()["video_path"] == str(native)
    assert str(native) in result.output_paths
    assert manifest["step_warnings"] == [warning]
    assert step_warnings_of({"variants": [result.to_variant_payload()]}) == [warning]


@pytest.mark.parametrize(
    ("config", "target", "exc", "warning", "absent"),
    [
        (
            RIFE,
            "interpolate_frame_files",
            SyntaxError("broken PNG file"),
            "The clip was not smoothed.",
            "interpolation",
        ),
        (
            TRIM,
            "finish_video_file",
            SVDExportError("FFmpeg failed"),
            "The clip was not trimmed or looped.",
            "finishing",
        ),
    ],
)
def test_a_failed_step_keeps_the_clip_and_says_so(
    tmp_path: Path, backend_fakes, usable, monkeypatch, config, target, exc, warning, absent
) -> None:
    monkeypatch.setattr(f"{STAGE}.{target}", _failing(exc))

    result, manifest = _run(tmp_path, _PassComfy(tmp_path), config)

    _assert_kept(result, manifest, tmp_path, warning)
    assert absent not in manifest


@pytest.mark.parametrize(
    ("config", "kind", "warning", "absent"),
    [
        (
            {"deflicker": True},
            "deflicker",
            "The clip was not deflickered.",
            "deflicker",
        ),
        ({"relay": True}, "upscale", "The clip was not upscaled.", "upscale"),
    ],
)
def test_a_failed_model_pass_keeps_the_clip_and_says_so(
    tmp_path: Path, backend_fakes, usable, config, kind, warning, absent
) -> None:
    client = _PassComfy(tmp_path, fail=kind)

    result, manifest = _run(tmp_path, client, _stage_config(**config))

    _assert_kept(result, manifest, tmp_path, warning)
    assert absent not in manifest


def test_a_file_in_use_is_tried_again_a_few_times(
    tmp_path: Path, backend_fakes, usable, monkeypatch
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(f"{STAGE}.finish_video_file", _failing(PermissionError("in use"), calls))

    result, manifest = _run(tmp_path, _PassComfy(tmp_path), TRIM)

    assert len(calls) == after_clip.FILE_IN_USE_ATTEMPTS
    _assert_kept(result, manifest, tmp_path, "The clip was not trimmed or looped.")


def test_retry_succeeds_once_the_file_is_free() -> None:
    calls: list[int] = []

    def action() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        return "done"

    assert retry_file_in_use(action) == "done"
    assert len(calls) == 3


@pytest.mark.parametrize("content", [None, b"", b"not a video"])
def test_a_missing_empty_or_broken_clip_is_not_usable(tmp_path: Path, content) -> None:
    clip = tmp_path / "clip.mp4"
    if content is not None:
        clip.write_bytes(content)
    if content and after_clip.resolve_ffmpeg_executable() is None:
        pytest.skip("decoding needs FFmpeg")

    assert clip_is_usable(clip) is False


def test_an_unusable_clip_still_fails_the_job(tmp_path: Path, backend_fakes, monkeypatch) -> None:
    monkeypatch.setattr(f"{STAGE}.clip_is_usable", lambda _path: False)
    monkeypatch.setattr(f"{STAGE}.finish_video_file", _failing(SVDExportError("no")))

    with pytest.raises(RuntimeError, match="does not decode"):
        _run(tmp_path, _PassComfy(tmp_path), TRIM)


@pytest.mark.parametrize("target", ["interpolate_frame_files", "finish_video_file"])
def test_a_cancel_stays_a_cancel(
    tmp_path: Path, backend_fakes, usable, monkeypatch, target
) -> None:
    monkeypatch.setattr(f"{STAGE}.{target}", _failing(CancellationError("stop")))

    with pytest.raises(CancellationError):
        _run(tmp_path, _PassComfy(tmp_path), RIFE if "interpolate" in target else TRIM)


def test_a_record_file_that_stays_in_use_does_not_fail_the_job(
    tmp_path: Path, backend_fakes, monkeypatch
) -> None:
    monkeypatch.setattr(f"{BACKEND}.atomic_write_json", _failing(PermissionError("in use")))
    client = _PassComfy(tmp_path)

    from tests.video.test_video13a_finishing import _frames_backend, _frames_request

    result = _frames_backend(client).execute(None, _frames_request(tmp_path))

    assert Path(result.primary_path).is_file()
    assert not result.manifest_path
    assert step_warnings_of(result.to_variant_payload()) == [
        "The clip's record file could not be written."
    ]


def test_the_pc_history_shows_the_warning() -> None:
    entry = SimpleNamespace(
        job_id="job-1",
        result=json.loads('{"variants": [{"step_warnings": ["The clip was not smoothed."]}]}'),
    )
    panel = SimpleNamespace(
        _entry_summary=lambda _e: SimpleNamespace(
            name="clip", type_label="Video", seed=1, details_lines=lambda: []
        ),
        _get_display_status=lambda _e: "Completed",
        _usable_output_folder=lambda _e: "run",
        _extract_output_folder=lambda _e: "run",
        _extract_failure_reason=lambda _e: "",
    )

    text = JobHistoryPanelV2._details_text(panel, entry)

    assert "Warning: The clip was not smoothed." in text
