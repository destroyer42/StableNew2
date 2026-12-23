"""LIM-LONG (LIMITS-AUDIT V2, V3): TI2V-5B 1.5.0 and Wan-Animate-2 driving video 1.4.0 take up to 121 frames.

No GPU, Comfy process, model or network: the catalogs, the length contract, the NJR builder and the executor (backend
``execute`` and the full queue path) run on fakes.  The older versions stay registered with their 81-frame cap so
stored jobs replay on the length they froze.  This demonstrates the code path only: it measures no time, memory or
drift at 121 frames (the GPU plan is ``docs/work_packages/LIM-LONG_121_frame_clips.md``).
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.video_workflow_controller import VideoWorkflowController
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.policy_warnings import accepted_warning_records
from src.pipeline.video import resolve_ffmpeg_executable
from src.queue.job_model import JobStatus
from src.video import ComfyWorkflowVideoBackend, VideoExecutionRequest
from src.video.motion_intent import frames_for_duration, length_policy
from src.video.motion_source_plan import (
    FPS_CONVERSION_NONE,
    FPS_CONVERSION_WORKFLOW_RATE,
    MotionSourceSettings,
    build_frame_plan,
    ffmpeg_filter_chain,
    motion_source_contract,
)
from src.video.video_backend_types import (
    CONTROL_NEGATIVE_PROMPT,
    CONTROL_PROMPT_TEXT,
    CONTROL_SOURCE_IMAGE,
)
from src.video.workflow_catalog import (
    WAN22_FRAMES_VERSION,
    WAN22_LONG_FRAME_COUNT_POLICY,
    WAN22_LONG_HISTORY_TIMEOUT_SECONDS,
    WAN22_LONG_VERSION,
    WAN22_WORKFLOW_ID,
)
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_DRIVE_ID,
    WAN_ANIMATE2_FRAME_COUNT_POLICY,
    WAN_ANIMATE2_LONG_FRAME_COUNT_POLICY,
    WAN_ANIMATE2_LONG_HISTORY_TIMEOUT_SECONDS,
    WAN_ANIMATE2_LONG_VERSION,
    WAN_ANIMATE2_PROMPT_ID,
    WAN_ANIMATE2_SPEED_VERSION,
    animate2_launch_attention,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_frame_count import (
    frame_count_advisory,
    frame_count_policy,
    frame_count_projection,
    legal_frame_counts,
    parse_frame_count,
)
from src.video.workflow_launch_attention import launch_attention
from src.video.workflow_registry import (
    OWNER_PICKER_VERSIONS,
    WorkflowRegistry,
    build_default_workflow_registry,
    latest_spec_per_workflow,
)
from tests.integration.test_pr_vid_120_neutral_video_queue import _build_stack
from tests.video.test_comfy_process_manager import fake_comfy_command
from tests.video.test_pr_vid_190_wan_animate2 import (
    _AnimateComfy,
    _driving_clip,
    _ManagedFake,
)
from tests.video.test_pr_vid_190_wan_animate2 import (
    _backend as _animate_backend,
)
from tests.video.test_pr_vid_wan_324_frames_out import _FramesComfy, _sha
from tests.video.test_vid_warm_373_a14b_reuse import _slot
from tests.video.test_wan22_experimental_workflow import _backend as _ti2v_backend

REGISTRY = build_default_workflow_registry()
TI2V_OLD_VERSIONS = ("1.1.0", "1.2.0", "1.3.0", "1.4.0")
ANIMATE_OLD_VERSIONS = ("1.0.0", "1.1.0", "1.2.0", "1.3.0")
ADVISORY_WORDS = ("Longer than 81 frames", "longer run", "drift")


def _spec(workflow_id: str, version: str) -> Any:
    return REGISTRY.get(workflow_id, version, allow_experimental=True)


def _reference(tmp_path: Path) -> Path:
    path = tmp_path / "reference.png"
    Image.new("RGB", (48, 80), "navy").save(path)
    return path


def _form(workflow_id: str, version: str, **extra: Any) -> dict[str, Any]:
    return {
        "workflow_id": workflow_id,
        "workflow_version": version,
        "prompt": "the woman turns and smiles",
        "negative_prompt": "",
        "experimental_opt_in": True,
        "seed": "11",
        **extra,
    }


def _capture(tmp_path: Path) -> tuple[VideoWorkflowController, list[Any]]:
    submitted: list[Any] = []
    service = SimpleNamespace(
        submit_njrs=lambda records, _policy: [submitted.extend(records) or "job-x"][0]
    )
    app = SimpleNamespace(job_service=service, output_dir=str(tmp_path / "out"))
    return VideoWorkflowController(app_controller=app), submitted


def _stage(njr: Any) -> dict[str, Any]:
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


# ---- registration, governance and the unchanged graph -----------------------------------------------------------


def test_the_new_versions_register_beside_the_old_ones_as_experimental() -> None:
    assert REGISTRY.list_versions(WAN22_WORKFLOW_ID) == [
        "1.0.0",
        *TI2V_OLD_VERSIONS,
        WAN22_LONG_VERSION,
        "1.6.0",  # LIMITS-VIDEO: the longer-length revision
        "1.7.0",  # VIDEO-01: v0.48.2
        "1.8.0",  # VIDEO-LIMITS-WARN
        "1.9.0",  # VIDEO-ADAPT-130: direct-video graph experiment
    ]
    assert REGISTRY.list_versions(WAN_ANIMATE2_DRIVE_ID) == [
        *ANIMATE_OLD_VERSIONS,
        WAN_ANIMATE2_LONG_VERSION,
        "1.5.0",  # ANIM-LONG: the 1.4.0 graph with WanAnimate2Cache
        "1.6.0",  # VIDEO-01: v0.48.2
        "1.7.0",  # VIDEO-01-HELPERS: v0.48.2 pose cache
        "1.8.0",  # ANIMATE2-FRAMES-OUT
        "1.9.0",  # ANIMATE2-FRAMES-OUT, pose cache
    ]
    # LIM-LONG gave prompt mode no new revision; LIMITS-VIDEO added 1.3.0 for it.
    assert REGISTRY.list_versions(WAN_ANIMATE2_PROMPT_ID) == [
        "1.0.0",
        "1.1.0",
        "1.2.0",
        "1.3.0",
        "1.4.0",  # VIDEO-01: v0.48.2
        "1.5.0",  # VIDEO-LIMITS-WARN
    ]
    for identity in (
        (WAN22_WORKFLOW_ID, WAN22_LONG_VERSION),
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION),
    ):
        spec = _spec(*identity)
        assert spec.is_experimental and spec.governance_state == "experimental"
        assert spec.pinned_revision == f"catalog:{identity[0]}@{identity[1]}"
        assert "LIM-LONG" in spec.governance_notes or "121" in spec.governance_notes


def test_ti2v_1_5_0_is_the_1_3_0_graph_with_a_longer_envelope() -> None:
    old, new = (
        _spec(WAN22_WORKFLOW_ID, WAN22_FRAMES_VERSION),
        _spec(WAN22_WORKFLOW_ID, WAN22_LONG_VERSION),
    )
    assert not old.is_experimental  # the approved 1.3.0 is untouched and stays the approved one
    assert new.backend_defaults["prompt_template"] == old.backend_defaults["prompt_template"]
    assert new.dependency_specs == old.dependency_specs
    assert new.input_bindings == old.input_bindings and new.output_bindings == old.output_bindings
    for key in (
        "runtime_policy",
        "resource_readiness",
        "output_policy",
        "source_preparation",
        "default_negative_prompt",
    ):
        assert new.backend_defaults[key] == old.backend_defaults[key], key
    assert old.backend_defaults["frame_count_policy"]["maximum"] == 81
    assert new.backend_defaults["frame_count_policy"] == {
        "default": 49,
        "minimum": 17,
        "maximum": 121,
        "step": 4,
        "offset": 1,
        "fps": 24,
        "advisory_above": 81,
    }
    assert new.backend_defaults["frame_count_policy"] == WAN22_LONG_FRAME_COUNT_POLICY


def test_animate2_1_4_0_is_the_1_3_0_graph_and_launch_with_a_longer_envelope() -> None:
    old = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_SPEED_VERSION)
    new = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION)
    assert new.backend_defaults["prompt_template"] == old.backend_defaults["prompt_template"]
    assert new.dependency_specs == old.dependency_specs and new.input_bindings == old.input_bindings
    for key in (
        "runtime_policy",
        "resource_readiness",
        "source_preparation",
        "operator_controls",
        "default_negative_prompt",
    ):
        assert new.backend_defaults[key] == old.backend_defaults[key], key
    assert old.backend_defaults["frame_count_policy"] == WAN_ANIMATE2_FRAME_COUNT_POLICY
    assert old.backend_defaults["frame_count_policy"]["maximum"] == 81
    assert new.backend_defaults["frame_count_policy"] == WAN_ANIMATE2_LONG_FRAME_COUNT_POLICY
    assert new.backend_defaults["frame_count_policy"]["maximum"] == 121
    assert (
        new.backend_defaults["frame_count_policy"]["default"] == 41
    )  # the default length does not move
    # The CK launch profile and the keep-warm grace follow the graph; every older version keeps its own launch.
    assert animate2_launch_attention(new) == animate2_launch_attention(old) == "ck"
    assert launch_attention(new) == "ck"
    assert new.backend_defaults["runtime_policy"]["keep_warm_between_jobs_seconds"] == 120
    assert animate2_launch_attention(_spec(WAN_ANIMATE2_DRIVE_ID, "1.2.0")) is None


@pytest.mark.parametrize("version", TI2V_OLD_VERSIONS)
def test_the_older_ti2v_versions_still_cap_at_81(version: str) -> None:
    spec = _spec(WAN22_WORKFLOW_ID, version)
    assert legal_frame_counts(spec)[-1] == 81
    assert "advisory_above" not in frame_count_policy(spec)  # type: ignore[operator]
    with pytest.raises(ValueError, match="from 17 to 81"):
        parse_frame_count(spec, 121)


def test_the_720p_ti2v_workflow_is_untouched() -> None:
    spec = _spec("wan22_ti2v_5b_i2v_720p_v1", "1.0.0")
    assert legal_frame_counts(spec)[-1] == 81 and not spec.is_experimental
    assert spec.backend_defaults["history_timeout_seconds"] == 1200


@pytest.mark.parametrize("version", ANIMATE_OLD_VERSIONS)
def test_the_older_animate2_versions_still_cap_at_81(version: str) -> None:
    for workflow_id in (WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_DRIVE_ID):
        if workflow_id == WAN_ANIMATE2_PROMPT_ID and version == "1.3.0":
            continue  # the prompt id's 1.3.0 is the LIMITS-VIDEO longer-length revision, not an older one
        spec = _spec(workflow_id, version)
        assert legal_frame_counts(spec)[-1] == 81
        assert "advisory_above" not in frame_count_policy(spec)  # type: ignore[operator]
        with pytest.raises(ValueError, match="from 17 to 81"):
            parse_frame_count(spec, 121)


def test_the_picker_offers_animate2_1_4_0_by_the_owners_pin_and_never_ti2v_1_5_0() -> None:
    offered = {
        s.workflow_id: s for s in latest_spec_per_workflow(REGISTRY.list_offerable_specs("comfy"))
    }
    # LIM-LONG rating (owner, 2026-12-06): 121 frames was better on motion in both Animate-2 pairs, so Animate-2 1.4.0 is
    # the picker's version (OWNER_PICKER_VERSIONS, which edits no published spec).  TI2V's rating was mixed and both
    # lengths looked poor, so TI2V 1.5.0 stays opt-in.  LIMITS-VIDEO (owner, 2026-12-07: warn, do not refuse) moved the
    # picker to the approved 1.6.0, which keeps the 49-frame default and warns above 81.
    # COMFY-0482-PICKER (2026-12-17): each of these is now its ComfyUI 0.48.2 copy (TI2V 1.7.0 of 1.6.0, the drive's pin
    # 1.6.0 of 1.4.0, prompt 1.4.0 of 1.3.0); TI2V 1.5.0 is still never offered.
    assert offered[WAN22_WORKFLOW_ID].workflow_version == "1.7.0"
    assert offered[WAN_ANIMATE2_DRIVE_ID].workflow_version == "1.6.0"
    assert offered[WAN_ANIMATE2_PROMPT_ID].workflow_version == "1.4.0"
    assert (
        OWNER_PICKER_VERSIONS[WAN_ANIMATE2_DRIVE_ID] == "1.6.0"
    )  # the copy of LONG; the pin names no spec of this file
    # Both new versions stay experimental, still carry the published flag, and stay selectable by an explicit version.
    for identity in (
        (WAN22_WORKFLOW_ID, WAN22_LONG_VERSION),
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION),
    ):
        spec = _spec(*identity)
        assert spec.is_experimental and spec.backend_defaults["picker_default"] is False
        assert REGISTRY.get_offerable(*identity).workflow_version == identity[1]
    # 1.3.0 stays registered and selectable by an explicit version (replay), and is no longer the picker's.
    assert (
        REGISTRY.get_offerable(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_SPEED_VERSION).workflow_version
        == WAN_ANIMATE2_SPEED_VERSION
    )


def test_the_pin_decides_among_animate2_versions_whatever_the_order_and_the_flag_still_ranks_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    older = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_SPEED_VERSION)
    newer = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION)
    # COMFY-0482-PICKER moved the live pin to the 0.48.2 copy 1.6.0; this test exercises the pin mechanism on 1.4.0.
    monkeypatch.setattr(
        "src.video.workflow_registry.OWNER_PICKER_VERSIONS",
        {WAN_ANIMATE2_DRIVE_ID: WAN_ANIMATE2_LONG_VERSION},
    )
    for order in ([older, newer], [newer, older]):
        assert latest_spec_per_workflow(order)[0].workflow_version == WAN_ANIMATE2_LONG_VERSION
    # Without the owner's pin the flag still keeps an opt-in version from displacing an older one (TI2V 1.5.0 here).
    ti2v_old = _spec(WAN22_WORKFLOW_ID, WAN22_FRAMES_VERSION)
    ti2v_new = _spec(WAN22_WORKFLOW_ID, WAN22_LONG_VERSION)
    for order in ([ti2v_old, ti2v_new], [ti2v_new, ti2v_old]):
        assert latest_spec_per_workflow(order)[0].workflow_version == WAN22_FRAMES_VERSION
    # Removing the pin returns Animate-2 to the flag's ordering (1.3.0 first).
    monkeypatch.setattr("src.video.workflow_registry.OWNER_PICKER_VERSIONS", {})
    for order in ([older, newer], [newer, older]):
        assert latest_spec_per_workflow(order)[0].workflow_version == WAN_ANIMATE2_SPEED_VERSION


def test_a_four_second_driver_now_defaults_to_the_93_frame_clip_of_the_picker_engine() -> None:
    picker = {
        s.workflow_id: s for s in latest_spec_per_workflow(REGISTRY.list_offerable_specs("comfy"))
    }[WAN_ANIMATE2_DRIVE_ID]
    policy = length_policy(frame_count_policy(picker))
    assert policy is not None and policy.maximum == 121 and policy.advisory_above == 81
    assert frames_for_duration(None, policy, window=4.0).frames == 93
    five = frames_for_duration(None, policy, window=5.1)
    assert five.frames == 121 and five.advisory  # the existing long-clip advisory above 81
    assert (
        frames_for_duration(None, policy, window=9.0).frames == 121
    )  # a longer driver is capped at 5 s
    assert (
        frames_for_duration(None, policy, window=5.0).frames == 117
    )  # the whole 5.0 s is 120 frames: the 4n+1 step below
    assert frames_for_duration(None, policy, window=3.0).advisory == ""


# ---- lengths and the advisory ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("identity", "default"),
    [
        ((WAN22_WORKFLOW_ID, WAN22_LONG_VERSION), 49),
        ((WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION), 41),
    ],
    ids=["ti2v_1_5_0", "animate2_1_4_0"],
)
def test_the_new_versions_offer_17_to_121_frames_and_refuse_beyond(identity, default) -> None:
    spec = _spec(*identity)
    assert legal_frame_counts(spec) == list(range(17, 122, 4))
    projection = frame_count_projection(spec)
    assert projection is not None and projection["default"] == default and projection["fps"] == 24
    assert projection["choices"][-1] == {"frames": 121, "seconds": 5.0}
    assert parse_frame_count(spec, "121") == 121 and parse_frame_count(spec, "") == default
    for illegal in (125, 120, 83):
        with pytest.raises(ValueError, match="from 17 to 121"):
            parse_frame_count(spec, illegal)


@pytest.mark.parametrize(
    "identity",
    [(WAN22_WORKFLOW_ID, WAN22_LONG_VERSION), (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION)],
    ids=["ti2v_1_5_0", "animate2_1_4_0"],
)
def test_the_advisory_is_shown_above_81_frames_and_never_above_it_refuses(identity) -> None:
    spec = _spec(*identity)
    projection = frame_count_projection(spec)
    assert projection is not None and projection["advisory_above"] == 81
    assert frame_count_advisory(projection, 81) == "" and frame_count_advisory(projection, 49) == ""
    for frames in (85, 101, 121):
        text = frame_count_advisory(projection, frames)
        assert all(word in text for word in ADVISORY_WORDS)
        assert parse_frame_count(spec, frames) == frames  # a warning, not a refusal (N1)

    policy = length_policy(frame_count_policy(spec))
    assert policy is not None and policy.advisory_above == 81 and policy.maximum == 121
    long_choice = frames_for_duration(5.0, policy)  # the seconds-first form: 5 s at 24 fps
    assert (
        long_choice.frames == 121
        and long_choice.clamped == ""
        and all(w in long_choice.advisory for w in ADVISORY_WORDS)
    )
    assert frames_for_duration(3.0, policy).advisory == ""  # 72 frames is inside the old range


def test_a_driver_window_of_five_seconds_now_gives_a_121_frame_clip_on_the_new_animate2_only() -> (
    None
):
    new = length_policy(frame_count_policy(_spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION)))
    old = length_policy(
        frame_count_policy(_spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_SPEED_VERSION))
    )
    assert new is not None and old is not None
    assert frames_for_duration(None, new, window=6.0).frames == 121
    assert frames_for_duration(None, old, window=6.0).frames == 81


# ---- the compiled graph and the frozen job ------------------------------------------------------------------------


class _CkManaged(_ManagedFake):
    """The managed fake whose ComfyUI source declares the CK attention switch the 1.3.0 and 1.4.0 launch verifies."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        command = fake_comfy_command(root, "--disable-pinned-memory", "--use-ck-attention")
        self.config = SimpleNamespace(base_url="http://x", command=list(command))


def _ti2v_request(tmp: Path, version: str, *, frames: int) -> VideoExecutionRequest:
    source = tmp / "source.png"
    source.write_bytes(b"png")
    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config={
            "workflow_id": WAN22_WORKFLOW_ID,
            "workflow_version": version,
            "seed": 7,
            "frame_count": frames,
            "source_preparation": {"target_dimensions": {"width": 480, "height": 832}},
        },
        output_dir=tmp / f"run-{version}-{frames}",
        input_image_path=source,
        prompt="the person turns toward the camera",
        negative_prompt="blurry",
        job_id="job",
        workflow_id=WAN22_WORKFLOW_ID,
        workflow_version=version,
        requested_controls=(CONTROL_SOURCE_IMAGE, CONTROL_PROMPT_TEXT, CONTROL_NEGATIVE_PROMPT),
        experimental_opt_in=True,
    )


def test_ti2v_1_5_0_compiles_the_121_frame_latent_and_the_same_graph_otherwise(
    tmp_path: Path,
) -> None:
    long_graph = (
        WorkflowCompiler()
        .compile(
            _spec(WAN22_WORKFLOW_ID, WAN22_LONG_VERSION),
            _ti2v_request(tmp_path, WAN22_LONG_VERSION, frames=121),
        )
        .backend_payload["prompt"]
    )
    short_graph = (
        WorkflowCompiler()
        .compile(
            _spec(WAN22_WORKFLOW_ID, WAN22_FRAMES_VERSION),
            _ti2v_request(tmp_path, WAN22_FRAMES_VERSION, frames=81),
        )
        .backend_payload["prompt"]
    )

    assert long_graph["8"]["inputs"]["length"] == 121 and short_graph["8"]["inputs"]["length"] == 81
    long_graph["8"]["inputs"]["length"] = 81
    assert long_graph == short_graph  # only the length differs between the two versions' graphs


def test_the_builder_freezes_121_frames_on_the_new_versions_and_refuses_it_on_the_old(
    tmp_path: Path,
) -> None:
    controller, submitted = _capture(tmp_path)
    controller.submit_video_workflow_job(
        source_image_path=_reference(tmp_path),
        form_data=_form(WAN22_WORKFLOW_ID, WAN22_LONG_VERSION, frame_count=121),
    )
    stage = _stage(submitted[-1])
    assert (stage["workflow_version"], stage["frame_count"], stage["fps"]) == (
        WAN22_LONG_VERSION,
        121,
        24,
    )
    record = submitted[-1].extra_metadata["video_workflow"]
    assert record["frame_count"] == 121 and record["approximate_seconds"] == 5.0
    assert record["experimental_opt_in"] is True
    assert accepted_warning_records(
        submitted[-1].extra_metadata
    )  # the experimental warning is the recorded opt-in

    clip = _driving_clip(tmp_path)
    controller.submit_video_workflow_job(
        source_image_path=_reference(tmp_path),
        form_data=_form(
            WAN_ANIMATE2_DRIVE_ID,
            WAN_ANIMATE2_LONG_VERSION,
            frame_count=121,
            pose_video_path=str(clip),
        ),
    )
    stage = _stage(submitted[-1])
    assert (stage["workflow_version"], stage["frame_count"], stage["fps"]) == (
        WAN_ANIMATE2_LONG_VERSION,
        121,
        24,
    )
    assert stage["pose_video_sha256"] == hashlib.sha256(clip.read_bytes()).hexdigest()

    queued_before = len(submitted)
    for workflow_id, version, extra in (
        (WAN22_WORKFLOW_ID, WAN22_FRAMES_VERSION, {}),
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_SPEED_VERSION, {"pose_video_path": str(clip)}),
    ):
        with pytest.raises(ValueError, match="cannot generate 121 frames"):
            controller.submit_video_workflow_job(
                source_image_path=_reference(tmp_path),
                form_data=_form(workflow_id, version, frame_count=121, **extra),
            )
    assert len(submitted) == queued_before  # nothing was queued by a refused job


# ---- executor path: the payload sent to Comfy -------------------------------------------------------------------------


def _fake_export(**kwargs: Any) -> Path:
    Path(kwargs["output_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(kwargs["output_path"]).write_bytes(b"mp4")
    return Path(kwargs["output_path"])


def _ti2v_executor(client: _FramesComfy) -> ComfyWorkflowVideoBackend:
    registry = WorkflowRegistry()
    for version in (WAN22_FRAMES_VERSION, WAN22_LONG_VERSION):
        registry.register(_spec(WAN22_WORKFLOW_ID, version))
    backend = _ti2v_backend(client)
    backend._workflow_registry = registry
    return backend


def test_ti2v_1_5_0_sends_a_121_frame_latent_through_the_executor_and_records_121(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("src.video.frames_out.export_image_sequence_video", _fake_export)
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.write_video_container_metadata", lambda *_a, **_k: True
    )
    client = _FramesComfy(tmp_path, frames=121)

    result = _ti2v_executor(client).execute(
        None, _ti2v_request(tmp_path, WAN22_LONG_VERSION, frames=121)
    )

    assert result is not None
    [queued] = client.queued
    assert queued["prompt"]["8"]["inputs"]["length"] == 121
    assert queued["prompt"]["11"]["class_type"] == "SaveImage"
    payload = result.to_variant_payload()
    assert (
        payload["frames_out"]["frame_count"] == 121
        and payload["frames_out"]["expected_frame_count"] == 121
    )
    assert payload["frames_out"]["reconciliation"]["status"] == "match"
    assert len(payload["frame_paths"]) == 121
    assert payload["frames_out"]["last_frame_sha256"] == _sha(Path(payload["frame_paths"][-1]))
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert (
        manifest["frame_count"] == 121
        and manifest["fps"] == 24
        and manifest["approximate_seconds"] == 5.0
    )


def test_ti2v_1_3_0_still_refuses_121_before_anything_is_queued(tmp_path: Path) -> None:
    client = _FramesComfy(tmp_path, frames=121)

    with pytest.raises(ValueError, match="cannot generate 121 frames"):
        _ti2v_executor(client).execute(
            None, _ti2v_request(tmp_path, WAN22_FRAMES_VERSION, frames=121)
        )

    assert client.queued == []


def test_the_history_wait_scales_with_the_longer_clip_and_the_old_waits_do_not_move() -> None:
    backend = ComfyWorkflowVideoBackend(history_timeout=120.0)
    ti2v_old, ti2v_new = (
        _spec(WAN22_WORKFLOW_ID, v) for v in (WAN22_FRAMES_VERSION, WAN22_LONG_VERSION)
    )
    ani_old, ani_new = (
        _spec(WAN_ANIMATE2_DRIVE_ID, v)
        for v in (WAN_ANIMATE2_SPEED_VERSION, WAN_ANIMATE2_LONG_VERSION)
    )

    assert (
        backend._history_timeout_for(ti2v_old) == 600.0
        and backend._history_timeout_for(ani_old) == 1200.0
    )
    assert (
        backend._history_timeout_for(ti2v_new) == float(WAN22_LONG_HISTORY_TIMEOUT_SECONDS) == 900.0
    )
    assert (
        backend._history_timeout_for(ani_new)
        == float(WAN_ANIMATE2_LONG_HISTORY_TIMEOUT_SECONDS)
        == 1800.0
    )
    # Proportional to the length at least (121 / 81 of the 81-frame wait), never shorter.
    assert 900 >= 600 * 121 / 81 and 1800 >= 1200 * 121 / 81


def test_animate2_1_4_0_sends_121_frames_through_the_queue_path_and_81_beside_it(
    tmp_path: Path,
) -> None:
    manager = _CkManaged(tmp_path)
    client = _AnimateComfy(tmp_path)
    backend = _animate_backend(client, manager)
    backend._warm_hold = _slot()[
        0
    ]  # 1.4.0 keeps its process warm; a private slot so no timer outlives the test
    repository, queue, service, _ = _build_stack(tmp_path, [backend])
    app = SimpleNamespace(job_service=service, output_dir=str(tmp_path / "output"))
    controller = VideoWorkflowController(app_controller=app)
    clip = _driving_clip(tmp_path)
    job_ids = [
        controller.submit_video_workflow_job(
            source_image_path=_reference(tmp_path),
            form_data=_form(
                WAN_ANIMATE2_DRIVE_ID,
                WAN_ANIMATE2_LONG_VERSION,
                frame_count=frames,
                seed="21",
                pose_video_path=str(clip),
            ),
        )
        for frames in (81, 121)
    ]
    try:
        for job_id in job_ids:
            service.runner.run_once(queue.get_job(job_id))
        done = [repository.get_job(job_id) for job_id in job_ids]
        assert [job.status for job in done] == [JobStatus.COMPLETED] * 2
        assert [p["prompt"]["10"]["inputs"]["length"] for p in client.queued] == [81, 121]
        assert all("18" in p["prompt"] for p in client.queued)  # the driving video is wired in both
        # Same seed in both jobs: only the length differs between the pair.
        assert [p["prompt"]["13"]["inputs"]["noise_seed"] for p in client.queued] == [21, 21]
    finally:
        service.runner.stop()
        repository.close()


# ---- preparing a driving clip of 100 frames or more ---------------------------------------------------------------------


def _eval_sum(expression: str, frame: int) -> int:
    """The value of a ``gte(N,i)*k+...`` expression at frame ``frame``, evaluated as FFmpeg would."""

    text = re.sub(r"gte\(N,(\d+)\)", lambda m: f"(N>={m.group(1)})", expression)
    return int(eval(text, {"__builtins__": {}}, {"N": frame}))  # noqa: S307 - digits, +, *, parentheses only


def _stamp_of(chain: str) -> str:
    match = re.search(r"setpts='([^']*)'", chain)
    assert match is not None
    return match.group(1)


def test_a_plan_of_99_frames_or_fewer_keeps_its_exact_flat_expression() -> None:
    contract = motion_source_contract(_spec(WAN_ANIMATE2_DRIVE_ID, "1.2.0"), "81")
    plan = build_frame_plan(
        MotionSourceSettings(0, None, FPS_CONVERSION_NONE),
        contract,
        rate=Fraction(24),
        available_frames=500,
    )
    stamp = _stamp_of(ffmpeg_filter_chain(plan))
    assert stamp == "+".join(f"gte(N,{i})*1" for i in range(1, 82)) and "((" not in stamp


def test_the_new_animate2_contract_allows_121_and_the_old_one_does_not() -> None:
    new = motion_source_contract(_spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION), "121")
    assert (new.output_frames, new.output_fps, new.workflow_version) == (121, 24, "1.4.0")
    with pytest.raises(ValueError):
        motion_source_contract(_spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_SPEED_VERSION), "121")


@pytest.mark.parametrize("conversion", [FPS_CONVERSION_NONE, FPS_CONVERSION_WORKFLOW_RATE])
def test_a_121_frame_plan_stamps_the_same_ticks_in_a_shallow_expression(conversion) -> None:
    contract = motion_source_contract(
        _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION), "121"
    )
    rate = Fraction(24) if conversion == FPS_CONVERSION_NONE else Fraction(25)
    plan = build_frame_plan(
        MotionSourceSettings(0, None, conversion), contract, rate=rate, available_frames=400
    )
    stamp = _stamp_of(ffmpeg_filter_chain(plan))

    # FFmpeg parses a flat sum of 100 or more terms with "Cannot allocate memory"; a longer plan is grouped instead.
    assert stamp.count("gte(") >= 100 and "(gte(" in stamp
    slots = [plan.source_indices.index(index) for index in plan.used_sources] + [plan.output_frames]
    for position in range(len(slots) - 1):
        assert _eval_sum(stamp, position) == slots[position] * plan.output_rate.denominator
    assert (
        max(len(run) for run in re.findall(r"\(*", stamp)) < 12
    )  # nesting depth stays logarithmic


@pytest.mark.skipif(resolve_ffmpeg_executable() is None, reason="FFmpeg is not installed")
def test_real_ffmpeg_accepts_the_121_frame_chain() -> None:
    contract = motion_source_contract(
        _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION), "121"
    )
    plan = build_frame_plan(
        MotionSourceSettings(0, None, FPS_CONVERSION_NONE),
        contract,
        rate=Fraction(24),
        available_frames=400,
    )
    command = [
        str(resolve_ffmpeg_executable()), "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=24:duration=6",
        "-vf", ffmpeg_filter_chain(plan), "-frames:v", "121", "-fps_mode", "passthrough", "-f", "null", "-",
    ]  # fmt: skip

    done = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)  # noqa: S603

    assert done.returncode == 0, done.stderr


def test_the_two_shot_option_never_plans_a_driven_shot_over_81_frames() -> None:
    from dataclasses import replace

    from src.video.two_shot_plan import (
        OFFERED_PAIRINGS,
        TwoShotRefused,
        plan_driven_then_prompt,
        shot_engine,
    )

    longest = {}
    for pairing in OFFERED_PAIRINGS:
        engine = shot_engine(_spec(pairing.driven_id, pairing.driven_version), (480, 832))
        # The engine itself may make more (1.4.0: 121); the pairing's cap is what the card plans with.
        if pairing.driven_max_frames is not None:
            engine = replace(
                engine, policy=replace(engine.policy, maximum=pairing.driven_max_frames)
            )
        longest[pairing.driven_version] = max(engine.policy.legal())
        prompt = shot_engine(_spec(pairing.prompt_engine_id, pairing.prompt_version), (480, 832))
        with pytest.raises(TwoShotRefused, match="at most 81 frames"):
            plan_driven_then_prompt(engine, prompt, driven_frames=93, prompt_frames=49)

    assert longest == {"1.3.0": 81, "1.4.0": 81, "1.6.0": 81}


# ---- the prepared driver always fits ComfyUI's upload limit (a 121-frame 4K driver was refused with HTTP 413) ---------


def _animate_long_spec() -> Any:
    return _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION)


def test_a_request_without_a_cover_scales_to_the_workflows_working_frame_and_is_bounded_for_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.video import motion_source_preparation as prep

    assert prep._default_cover(_animate_long_spec()) == (832, 832)
    assert prep._default_cover(SimpleNamespace(backend_defaults={})) is None
    seen: list[Any] = []
    monkeypatch.setattr(
        prep,
        "prepare_motion_source",
        lambda request, **_kw: seen.append(request) or SimpleNamespace(status="prepared"),
    )
    form = {"pose_video_path": str(tmp_path / "driver.mp4"), "frame_count": 121}
    prep.prepare_for_form(_animate_long_spec(), form, {"unit": "seconds"}, tmp_path)
    prep.prepare_for_form(
        _animate_long_spec(), form, {"unit": "seconds", "cover": [480, 832]}, tmp_path
    )
    assert [(r.cover, r.for_upload) for r in seen] == [((832, 832), True), ((480, 832), True)]


def test_a_driver_that_still_cannot_fit_is_refused_before_submit_and_the_encode_is_capped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.video import motion_source_preparation as prep
    from tests.video.test_v1_driver_intent import _prepare

    monkeypatch.setattr(prep, "MAX_UPLOADABLE_BYTES", 1000)
    outcome, commands = _prepare(tmp_path, cover=None, encoded_bytes=2000, for_upload=True)
    assert outcome.status == prep.STATUS_FAILED_PREPARATION
    assert outcome.code == "output_too_large_to_upload" and "ComfyUI accepts" in outcome.message
    assert not list((tmp_path / "out").rglob("*.mp4"))  # nothing kept
    encode = next(c.split() for c in commands if "-fs" in c.split())
    assert (
        encode[encode.index("-fs") + 1] == "1001"
    )  # FFmpeg stops one byte past what one upload takes

    (tmp_path / "ok").mkdir()
    ok, _ = _prepare(tmp_path / "ok", cover=None, encoded_bytes=900, for_upload=True)
    assert ok.status == prep.STATUS_PREPARED, ok.message


def test_the_client_refuses_an_oversized_upload_before_sending_a_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.video import comfy_api_client as client_module

    sent: list[Any] = []
    client = client_module.ComfyApiClient()
    monkeypatch.setattr(client._transport, "request_json", lambda *a, **k: sent.append(a) or {})
    monkeypatch.setattr(client_module, "MAX_UPLOAD_BODY_BYTES", 1000)
    big, small = tmp_path / "big.mp4", tmp_path / "small.mp4"
    big.write_bytes(b"x" * 1001)
    small.write_bytes(b"x" * 1000)
    with pytest.raises(client_module.UploadTooLargeError, match="more than ComfyUI accepts"):
        client.upload_image(big)
    assert sent == []
    client.upload_image(small)
    assert len(sent) == 1


@pytest.mark.skipif(resolve_ffmpeg_executable() is None, reason="FFmpeg is not installed")
def test_a_4k_driver_prepared_at_121_frames_is_scaled_and_stays_under_the_upload_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.video import motion_source_preparation as prep

    clip = tmp_path / "driver_4k.mp4"
    command = [
        str(resolve_ffmpeg_executable()), "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=24:duration=6",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p", "-y", str(clip),
    ]  # fmt: skip
    made = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)  # noqa: S603
    assert made.returncode == 0, made.stderr

    spec = _animate_long_spec()
    outcome = prep.prepare_for_form(
        spec,
        {"pose_video_path": str(clip), "frame_count": 121},
        {"unit": "seconds", "fps_conversion": FPS_CONVERSION_WORKFLOW_RATE},
        tmp_path / "out",
    )
    assert outcome.status == prep.STATUS_PREPARED, outcome.message
    derived = outcome.record["derived"]
    assert derived["frames"] == 121
    assert (derived["coded_width"], derived["coded_height"]) == (
        1480,
        832,
    )  # not the 3840x2160 source
    assert outcome.record["processing"]["resize"]["policy"] == "driver-cover"
    assert 0 < derived["size_bytes"] < prep.MAX_UPLOADABLE_BYTES

    contract = motion_source_contract(spec, 121)
    kept = prep.validate_prepared_record(outcome.record, original_path=clip, contract=contract)
    assert kept["derived"]["sha256"] == derived["sha256"]
    # A record whose file is over the limit (made before this check, or by hand) is refused at admission, not at submit.
    monkeypatch.setattr(prep, "MAX_UPLOADABLE_BYTES", derived["size_bytes"] - 1)
    with pytest.raises(prep.PreparedMotionSourceError, match="more than ComfyUI accepts"):
        prep.validate_prepared_record(outcome.record, original_path=clip, contract=contract)
