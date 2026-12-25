from __future__ import annotations

import json
import subprocess
from pathlib import Path

from PIL import Image

from src.video import container_metadata


def test_write_video_container_metadata_uses_standard_ffmpeg_tags(
    monkeypatch,
    tmp_path: Path,
) -> None:
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"mp4")
    ffmpeg_path = tmp_path / "ffmpeg.exe"
    ffmpeg_path.write_bytes(b"")
    calls: list[list[str]] = []

    monkeypatch.setattr(container_metadata, "resolve_ffmpeg_executable", lambda: ffmpeg_path)

    def _fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"mp4-with-meta")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(container_metadata.subprocess, "run", _fake_run)

    ok = container_metadata.write_video_container_metadata(
        video_path,
        {
            "stage": "video_workflow",
            "backend_id": "comfy",
            "job_id": "job-123",
            "run_id": "run-123",
            "prompt": "cinematic dolly shot",
            "negative_prompt": "blurry",
            "workflow_id": "synthetic_anchor_video_v1",
            "config": {"fps": 16, "strength": 0.45},
            "manifest_path": str(tmp_path / "manifests" / "clip.json"),
        },
    )

    assert ok is True
    ffmpeg_cmd = calls[-1]
    assert ffmpeg_cmd[0] == str(ffmpeg_path)
    assert "-codec" in ffmpeg_cmd
    assert "copy" in ffmpeg_cmd
    metadata_args = [
        ffmpeg_cmd[index + 1] for index, value in enumerate(ffmpeg_cmd[:-1]) if value == "-metadata"
    ]
    assert any(item.startswith("title=clip") for item in metadata_args)
    assert any(item.startswith("software=StableNew") for item in metadata_args)
    assert any(item.startswith("comment=video_workflow | comfy") for item in metadata_args)
    description = next(
        (item[len("description=") :] for item in metadata_args if item.startswith("description=")),
        None,
    )
    assert description is not None, "Expected description metadata in ffmpeg arguments"
    description_payload = json.loads(description)
    assert description_payload["schema"] == container_metadata.VIDEO_CONTAINER_METADATA_SCHEMA
    assert description_payload["workflow_id"] == "synthetic_anchor_video_v1"
    assert description_payload["config"]["fps"] == 16


def test_write_video_container_metadata_preserves_additional_machine_tags(
    monkeypatch,
    tmp_path: Path,
) -> None:
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"mp4")
    ffmpeg_path = tmp_path / "ffmpeg.exe"
    ffmpeg_path.write_bytes(b"")
    calls: list[list[str]] = []
    monkeypatch.setattr(container_metadata, "resolve_ffmpeg_executable", lambda: ffmpeg_path)

    def _fake_run(command, **_kwargs):
        calls.append(list(command))
        Path(command[-1]).write_bytes(b"mp4-with-meta")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(container_metadata.subprocess, "run", _fake_run)

    assert container_metadata.write_video_container_metadata(
        video_path,
        {"stage": "svd_native", "backend_id": "svd_native"},
        additional_tags={"stablenew_provenance_schema": "stablenew.video-provenance.v2.6"},
    )

    metadata_args = [
        calls[-1][index + 1] for index, value in enumerate(calls[-1][:-1]) if value == "-metadata"
    ]
    assert "stablenew_provenance_schema=stablenew.video-provenance.v2.6" in metadata_args


def test_build_public_media_payload_includes_secondary_motion_summary() -> None:
    payload = container_metadata.build_public_media_payload(
        {
            "stage": "video_workflow",
            "backend_id": "comfy",
            "secondary_motion": {
                "intent": {"enabled": True, "mode": "observe", "intent": "micro_sway"},
                "primary_policy": {
                    "policy_id": "observe_policy_v1",
                    "enabled": True,
                    "backend_mode": "observe_shared_postprocess_candidate",
                    "intensity": 0.25,
                    "cap_pixels": 12,
                },
            },
        },
        media_type="video",
    )

    assert payload["secondary_motion"]["status"] == "observe"
    assert payload["secondary_motion"]["policy_id"] == "observe_policy_v1"


def test_read_video_container_metadata_uses_ffprobe_tags(monkeypatch, tmp_path: Path) -> None:
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"mp4")
    ffprobe_path = tmp_path / "ffprobe.exe"
    ffprobe_path.write_bytes(b"")

    monkeypatch.setattr(container_metadata, "_resolve_ffprobe_executable", lambda: ffprobe_path)
    monkeypatch.setattr(
        container_metadata.subprocess,
        "run",
        lambda cmd, **_kwargs: subprocess.CompletedProcess(
            cmd,
            0,
            json.dumps(
                {
                    "format": {
                        "tags": {
                            "title": "clip",
                            "software": "StableNew",
                            "comment": "video_workflow | comfy",
                        }
                    }
                }
            ),
            "",
        ),
    )

    tags = container_metadata.read_video_container_metadata(video_path)

    assert tags["title"] == "clip"
    assert tags["software"] == "StableNew"
    assert tags["comment"] == "video_workflow | comfy"


def test_write_and_read_gif_container_metadata(tmp_path: Path) -> None:
    gif_path = tmp_path / "clip.gif"
    frame0 = Image.new("RGB", (8, 8), "red")
    frame1 = Image.new("RGB", (8, 8), "blue")
    frame0.save(gif_path, format="GIF", save_all=True, append_images=[frame1], duration=80, loop=0)

    ok = container_metadata.write_video_container_metadata(
        gif_path,
        {
            "stage": "assembled_video",
            "backend_id": "stablenew",
            "prompt": "looping hero shot",
            "config": {"fps": 12},
        },
    )

    assert ok is True
    tags = container_metadata.read_video_container_metadata(gif_path)
    payload = json.loads(tags["comment"])
    assert payload["schema"] == container_metadata.VIDEO_CONTAINER_METADATA_SCHEMA
    assert payload["stage"] == "assembled_video"
    assert payload["config"]["fps"] == 12


def _written_description(
    monkeypatch, tmp_path: Path, payload: dict, *, limited: bool = True
) -> tuple[bool, list[str], dict]:
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"mp4")
    ffmpeg_path = tmp_path / "ffmpeg.exe"
    ffmpeg_path.write_bytes(b"")
    calls: list[list[str]] = []
    monkeypatch.setattr(container_metadata, "resolve_ffmpeg_executable", lambda: ffmpeg_path)
    monkeypatch.setattr(container_metadata, "_COMMAND_LINE_IS_LIMITED", limited)

    def _fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        # What Windows does with a longer command line: the clip used to keep no StableNew tag at all.
        if limited and len(subprocess.list2cmdline(cmd).encode("utf-16-le")) // 2 > 32_767:
            raise OSError(206, "The filename or extension is too long")
        Path(cmd[-1]).write_bytes(b"mp4-with-meta")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(container_metadata.subprocess, "run", _fake_run)
    ok = container_metadata.write_video_container_metadata(video_path, payload)
    command = calls[-1]
    [description] = [
        command[index + 1][len("description=") :]
        for index, value in enumerate(command[:-1])
        if value == "-metadata" and command[index + 1].startswith("description=")
    ]
    return ok, command, json.loads(description)


def test_settings_too_long_for_a_command_line_are_left_out_and_the_clip_keeps_its_tags(
    monkeypatch, tmp_path: Path, caplog
) -> None:
    # About 40,000 characters of settings: under the 64 KB soft limit, over what Windows takes as a command line.
    config = {f"node_{index:04d}": {"text": 'a "quoted" value ' * 4} for index in range(450)}
    payload = {
        "stage": "video_workflow",
        "backend_id": "comfy",
        "job_id": "job-long",
        "prompt": "a long walk",
        "workflow_id": "workflow_x",
        "manifest_path": str(tmp_path / "manifests" / "clip.json"),
        "config": config,
    }

    with caplog.at_level("WARNING"):
        ok, command, description = _written_description(monkeypatch, tmp_path, payload)

    assert ok is True
    assert len(subprocess.list2cmdline(command)) <= 32_767
    assert description["metadata_truncated"] is True and "config" not in description
    assert description["job_id"] == "job-long" and description["prompt"] == "a long walk"
    assert description["manifest_path"].endswith("clip.json")  # where the full record is
    assert "shortened" in caplog.text


def test_a_very_long_prompt_and_inputs_are_cut_until_the_command_fits(
    monkeypatch, tmp_path: Path
) -> None:
    payload = {
        "stage": "video_workflow",
        "job_id": "job-longer",
        "prompt": "word " * 9_000,
        "compiled_inputs": {f"input_{index:04d}": "x" * 60 for index in range(600)},
        "config": {"fps": 16},
    }

    ok, command, description = _written_description(monkeypatch, tmp_path, payload)

    assert ok is True
    assert len(subprocess.list2cmdline(command)) <= 32_767
    assert description["metadata_truncated"] is True and description["job_id"] == "job-longer"
    assert "compiled_inputs" not in description and len(description["prompt"]) <= 2_000


def test_ordinary_metadata_is_written_whole_and_without_a_warning(
    monkeypatch, tmp_path: Path, caplog
) -> None:
    payload = {"stage": "video_workflow", "job_id": "job-short", "config": {"fps": 16}}

    with caplog.at_level("WARNING"):
        ok, _command, description = _written_description(monkeypatch, tmp_path, payload)

    assert ok is True and description["config"] == {"fps": 16}
    assert "metadata_truncated" not in description and "shortened" not in caplog.text


def test_characters_that_count_double_on_windows_are_measured_so(
    monkeypatch, tmp_path: Path
) -> None:
    # 20,000 characters, 40,000 UTF-16 units: fits when counted in characters, refused by Windows.
    payload = {
        "stage": "video_workflow",
        "job_id": "job-emoji",
        "config": {"note": chr(0x1F600) * 20_000},
    }

    ok, _command, description = _written_description(monkeypatch, tmp_path, payload)

    assert ok is True and description["metadata_truncated"] is True and "config" not in description


def test_where_the_command_line_has_no_limit_nothing_is_shortened(
    monkeypatch, tmp_path: Path
) -> None:
    config = {f"node_{index:04d}": "x" * 80 for index in range(450)}
    payload = {"stage": "video_workflow", "job_id": "job-other-os", "config": config}

    ok, _command, description = _written_description(monkeypatch, tmp_path, payload, limited=False)

    assert (
        ok is True and description["config"] == config and "metadata_truncated" not in description
    )


def test_a_command_still_too_long_after_shortening_says_so(
    monkeypatch, tmp_path: Path, caplog
) -> None:
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"mp4")
    monkeypatch.setattr(
        container_metadata, "resolve_ffmpeg_executable", lambda: tmp_path / "ffmpeg.exe"
    )
    monkeypatch.setattr(container_metadata, "_COMMAND_LINE_IS_LIMITED", True)

    def _refused(_cmd, **_kwargs):
        raise OSError(206, "The filename or extension is too long")

    monkeypatch.setattr(container_metadata.subprocess, "run", _refused)

    with caplog.at_level("WARNING"):
        ok = container_metadata.write_video_container_metadata(
            video_path, {"job_id": "job-tag"}, additional_tags={"provenance": "y" * 40_000}
        )

    assert ok is False and video_path.read_bytes() == b"mp4"
    assert "still too long" in caplog.text and "shortened to fit" not in caplog.text
