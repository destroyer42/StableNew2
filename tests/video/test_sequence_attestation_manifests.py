"""A sequence job's licence attestation reaches its ledger, its run metadata and its assembled movie's manifest.

The single-clip manifest already copied ``licence_attestation`` (VID-LTX-OPTION); a sequence's ledger
(``sequence_manifest_path``), its ``sequence_artifact`` and the assembled movie's manifest did not.  A job without one
keeps exactly its historical shape.  No GPU, runtime or network; the real FFmpeg test skips without FFmpeg.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.pipeline.video import resolve_ffmpeg_executable
from src.pipeline.video_sequence_executor import sequence_artifact_payload
from src.video.licence_attestation import ATTESTATION_KEY
from src.video.movie_assembly_engine import run_movie_assembly
from src.video.sequence_assembly import freeze_sequence_assembly
from src.video.sequence_ledger import read_ledger
from tests.video.test_pr_vid_seq_330_executor import (
    Segments,
    _executor,
    _fake_assemble,
    _plan,
    _png,
    _source,
)

RECORD = {
    "attested": True,
    "text_version": "ltx25-non-explicit-1",
    "attested_at": "2026-11-28T12:00:00+00:00",
}


def _capturing_assemble(calls: list[dict[str, Any]]) -> Any:
    def assemble(frames: Any, plan: Any, **kw: Any) -> Any:
        calls.append(dict(kw))
        kw.pop("manifest_extra", None)
        return _fake_assemble(frames, plan, **kw)

    return assemble


def test_the_attestation_is_recorded_in_the_ledger_payload_and_movie_manifest(
    tmp_path: Path,
) -> None:
    plan = _plan(2)
    calls: list[dict[str, Any]] = []
    executor = _executor(
        tmp_path, plan, Segments(tmp_path), assemble=_capturing_assemble(calls), attestation=RECORD
    )

    outcome = executor.execute(source_image_path=_source(tmp_path))

    assert read_ledger(outcome.ledger_path).licence_attestation == RECORD
    assert json.loads(outcome.ledger_path.read_text(encoding="utf-8"))[ATTESTATION_KEY] == RECORD
    assert sequence_artifact_payload(outcome, plan)[ATTESTATION_KEY] == RECORD
    assert calls[0]["manifest_extra"] == {ATTESTATION_KEY: RECORD}


def test_a_job_without_one_keeps_its_historical_shape(tmp_path: Path) -> None:
    plan = _plan(2)
    calls: list[dict[str, Any]] = []
    outcome = _executor(
        tmp_path, plan, Segments(tmp_path), assemble=_capturing_assemble(calls)
    ).execute(source_image_path=_source(tmp_path))

    assert ATTESTATION_KEY not in json.loads(outcome.ledger_path.read_text(encoding="utf-8"))
    assert ATTESTATION_KEY not in sequence_artifact_payload(outcome, plan)
    assert "manifest_extra" not in calls[0]


@pytest.mark.skipif(resolve_ffmpeg_executable() is None, reason="FFmpeg is not installed")
def test_the_engine_writes_the_extra_keys_but_never_lets_them_replace_its_own(
    tmp_path: Path,
) -> None:
    frames = [_png(tmp_path / "frames" / f"f{n}.png", 30 + n) for n in range(3)]
    spec = freeze_sequence_assembly(frames, _plan(1))

    outcome = run_movie_assembly(
        spec,
        run_dir=tmp_path / "run",
        job_id="job-1",
        manifest_extra={ATTESTATION_KEY: RECORD, "job_id": "forged", "total_frames": 99},
    )

    manifest = json.loads(Path(outcome.manifest_path).read_text(encoding="utf-8"))
    assert manifest[ATTESTATION_KEY] == RECORD
    assert manifest["job_id"] == "job-1" and manifest["total_frames"] == 3
