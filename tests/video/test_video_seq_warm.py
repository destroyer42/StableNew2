"""VIDEO-SEQ-WARM (A): a sequence that ends well hands its owned ComfyUI to the warm-hold slot, as a standalone clip does."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.services.runtime_warm_hold import RuntimeWarmHold
from src.video import comfy_workflow_backend as cwb
from src.video.comfy_warm_family import claim_key
from tests.video.test_pr_vid_seq_330_backend import (
    POLICY_VERSION,
    WAN_ID,
    _backend,
    _FakeComfy,
    _released,
    _request,
)

PID = 4242


@pytest.fixture
def warm_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cwb, "_keep_warm_seconds", lambda spec: 120)
    backend = _backend(_FakeComfy(tmp_path))
    backend._warm_hold = RuntimeWarmHold(
        spawn=lambda **_kw: None
    )  # no grace watcher thread in a test
    backend._owned_running_pid = lambda: PID
    return backend


def _claim(backend):
    spec = backend._workflow_registry.get(WAN_ID, POLICY_VERSION, allow_experimental=True)
    return backend._warm_hold.claim(
        runtime=cwb.RUNTIME_COMFY,
        key=claim_key(spec, backend._warm_hold, backend._workflow_registry),
        current_pid=lambda: PID,
    )


def test_a_completed_sequence_holds_the_process_and_the_next_job_claims_it_warm(
    tmp_path: Path, warm_backend
) -> None:
    release = _released(warm_backend)
    warm_backend.execute(None, _request(tmp_path, hold=True))

    outcome = warm_backend.release_for_sequence([(WAN_ID, POLICY_VERSION)], completed=True)

    assert outcome["held"] is True and outcome["pid"] == PID
    assert release.call_count == 0  # the process was not stopped
    claim = _claim(warm_backend)
    assert (
        claim.warm and claim.pid == PID
    )  # the next job (a clip or a sequence's first segment) reuses it


def test_a_failed_or_cancelled_sequence_releases_the_process(tmp_path: Path, warm_backend) -> None:
    release = _released(warm_backend)
    warm_backend.execute(None, _request(tmp_path, hold=True))

    outcome = warm_backend.release_for_sequence([(WAN_ID, POLICY_VERSION)], completed=False)

    assert outcome == {"released": True} and release.call_count == 1
    assert not _claim(warm_backend).warm


def test_a_finishing_pass_or_a_replaced_process_is_released_not_held(
    tmp_path: Path, warm_backend
) -> None:
    release = _released(warm_backend)
    warm_backend.execute(None, _request(tmp_path, hold=True))
    warm_backend._sequence_finishing = True
    assert warm_backend.release_for_sequence([(WAN_ID, POLICY_VERSION)], completed=True) == {
        "released": True
    }

    warm_backend.execute(None, _request(tmp_path, hold=True))
    warm_backend._owned_running_pid = lambda: PID + 1  # not the process the sequence warmed
    warm_backend.release_for_sequence([(WAN_ID, POLICY_VERSION)], completed=True)
    assert release.call_count == 2


# ----------------------------------------------------------------------------- (B) a root clip's smoothed movie

import hashlib  # noqa: E402
import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from src.video.sequence_plan import ROOT_PARENT  # noqa: E402
from src.video.storyboard_smoothing import smoothed_lead_in  # noqa: E402


def _root_clip(tmp_path: Path, *, smoothed: bool) -> SimpleNamespace:
    movie = tmp_path / "clip_smooth.mp4"
    movie.write_bytes(b"the root clip's smoothed movie")
    backend = {"interpolation": None}
    if smoothed:
        backend["interpolation"] = {
            "video_path": str(movie),
            "input_frame_count": 81,
            "output_frame_count": 162,
            "input_fps": 16,
            "output_fps": 32,
            "multiplier": 2,
        }
    manifest = tmp_path / "backend_manifest.json"
    manifest.write_text(json.dumps(backend), encoding="utf-8")
    job = SimpleNamespace(
        result={"metadata": {"video_workflow_artifact": {"manifest_paths": [str(manifest)]}}}
    )
    return SimpleNamespace(
        repo=SimpleNamespace(get_job_model=lambda job_id: job),
        tree=SimpleNamespace(root=SimpleNamespace(job_id="root-job"), takes=()),
        movie=movie,
    )


def test_a_continue_from_a_smoothed_root_clip_gets_its_smoothed_movie_as_the_lead_in(
    tmp_path: Path,
) -> None:
    world = _root_clip(tmp_path, smoothed=True)
    request = SimpleNamespace(smooth=True, parent_id=ROOT_PARENT)

    record = smoothed_lead_in(world.repo, world.tree, request, object(), str(tmp_path))

    assert (
        record
        == {
            "job_id": "root-job",
            "path": str(world.movie),
            "sha256": hashlib.sha256(world.movie.read_bytes()).hexdigest(),
            "multiplier": 2,
            "output_fps": 32,
            "native_fps": 16,
            "frames": 81,
            "output_frames": 162,  # = frames * multiplier, the rule the executor checks before reusing it
        }
    )  # same shape as a take's record, so the executor smooths only the new frames plus the seam context


def test_a_root_clip_that_was_not_smoothed_or_a_job_with_smoothing_off_records_nothing(
    tmp_path: Path,
) -> None:
    plain = _root_clip(tmp_path, smoothed=False)
    request = SimpleNamespace(smooth=True, parent_id=ROOT_PARENT)
    assert smoothed_lead_in(plain.repo, plain.tree, request, object(), str(tmp_path)) is None
    off = SimpleNamespace(smooth=False, parent_id=ROOT_PARENT)
    smoothed = _root_clip(tmp_path, smoothed=True)
    assert smoothed_lead_in(smoothed.repo, smoothed.tree, off, object(), str(tmp_path)) is None
    assert smoothed_lead_in(smoothed.repo, smoothed.tree, request, None, str(tmp_path)) is None
