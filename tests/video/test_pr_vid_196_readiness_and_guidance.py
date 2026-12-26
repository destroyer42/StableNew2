"""PR-VID-196 workstreams C and D: advisory readiness and display-only motion guidance.

Pure functions over real registered specs and constructed facts: no media, runtime or GUI.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import hashlib
import inspect
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.video import motion_source_readiness as readiness
from src.video.driving_video_inspection import DrivingVideoFacts
from src.video.motion_source_readiness import (
    ASPECT_RATIO_DIFFERENCE_ADVISORY_FRACTION,
    DRIVING_CROP_DISCARD_ADVISORY_FRACTION,
    DRIVING_UPSCALE_ADVISORY_FACTOR,
    FPS_DIFFERENCE_ADVISORY_FRACTION,
    SOURCE_CROP_DISCARD_ADVISORY_FRACTION,
    VERIFIED_POSE_FRAME_CONSUMPTION_REVISIONS,
    DrivingFrameConsumption,
    OutputTiming,
    assess_motion_source,
    driving_frame_consumption,
    requested_output_timing,
)
from src.video.workflow_catalog_comfy_048 import COMFY_048_REVISION
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_BASELINE_VERSION,
    WAN_ANIMATE2_CONTROLS_VERSION,
    WAN_ANIMATE2_DRIVE_ID,
    WAN_ANIMATE2_PROMPT_ID,
    WAN_ANIMATE2_RUNTIME_VERSION,
)
from src.video.workflow_motion_guidance import (
    BASIS_RUNTIME,
    BASIS_TESTED,
    BASIS_UNRESOLVED,
    BASIS_UNTESTED,
    MODE_ANIMATE2_DRIVING,
    MODE_ANIMATE2_PROMPT,
    MODE_UNSUPPORTED,
    MODE_WAN22_PROMPT,
    TOPIC_CAMERA,
    TOPIC_IDENTITY,
    TOPIC_SUBJECT,
    guidance_mode,
    motion_guidance,
    motion_readiness_projection,
)
from src.video.workflow_source_preparation import WorkflowSourceGeometry, cover_crop_box

TI2V_ID = "wan22_ti2v_5b_i2v_v1"
REGISTRY = DefaultWorkflowRegistryPort()


def _spec(workflow_id: str, version: str) -> Any:
    return REGISTRY.get(workflow_id, version)


def _geometry(
    source: tuple[int, int],
    target: tuple[int, int] = (480, 832),
    *,
    stored: tuple[int, int] | None = None,
    exif: int = 1,
) -> WorkflowSourceGeometry:
    box = cover_crop_box(source, target)
    return WorkflowSourceGeometry(
        stored_dimensions={"width": (stored or source)[0], "height": (stored or source)[1]},
        source_dimensions={"width": source[0], "height": source[1]},
        exif_orientation=exif,
        target_dimensions={"width": target[0], "height": target[1]},
        prepared_dimensions={"width": target[0], "height": target[1]},
        source_orientation="landscape" if source[0] > source[1] else "portrait",
        orientation="portrait" if target[1] > target[0] else "landscape",
        orientation_rule="rule",
        policy="cover_resize_center_crop",
        crop_box=box,
    )


def _facts(
    width: int = 480,
    height: int = 832,
    *,
    fps: float | None = 24.0,
    frames: int | None = 41,
    basis: str = "reported",
    duration: float | None = None,
    variable: bool = False,
    rotation: int = 0,
) -> DrivingVideoFacts:
    display = (height, width) if rotation % 2 else (width, height)
    return DrivingVideoFacts(
        container_format="mov,mp4",
        codec_name="h264",
        pixel_format="yuv420p",
        coded_width=width,
        coded_height=height,
        rotation_quadrants=rotation,
        display_width=display[0],
        display_height=display[1],
        sample_aspect_ratio="",
        reported_fps=fps,
        fps_basis="average" if fps else "unknown",
        fps_is_variable_suspected=variable,
        reported_frame_count=frames if basis == "reported" else None,
        estimated_frame_count=frames if basis == "estimated" else None,
        frame_count_basis=basis if frames is not None else "unknown",
        duration_seconds=duration
        if duration is not None
        else (frames / fps if frames and fps else None),
        duration_basis="stream",
    )


VERIFIED = DrivingFrameConsumption(True, "verified", "one for one", "73c9bad4")
UNVERIFIED = DrivingFrameConsumption(False, "not verified for this runtime")
OUTPUT = OutputTiming(frame_count=41, fps=24, seconds=1.7, from_default=True)


def _codes(assessment) -> list[str]:
    return [item.code for item in assessment.advisories]


# ------------------------------------------------------------------ output timing (policy reuse)


def test_requested_output_timing_uses_the_existing_frame_count_policy():
    spec = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION)
    default = requested_output_timing(spec, "")
    assert default == OutputTiming(frame_count=41, fps=24, seconds=1.7, from_default=True)
    chosen = requested_output_timing(spec, "81")
    assert chosen == OutputTiming(frame_count=81, fps=24, seconds=3.4, from_default=False)
    assert requested_output_timing(spec, "40") is None  # not a legal 4n+1 length: not invented
    assert requested_output_timing(_spec(TI2V_ID, "1.0.0"), "") is None  # no policy declared


# ------------------------------------------------------------------ thresholds are named + tested


def test_thresholds_are_named_module_constants():
    for name in (
        "SOURCE_CROP_DISCARD_ADVISORY_FRACTION",
        "DRIVING_CROP_DISCARD_ADVISORY_FRACTION",
        "ASPECT_RATIO_DIFFERENCE_ADVISORY_FRACTION",
        "DRIVING_UPSCALE_ADVISORY_FACTOR",
        "FPS_DIFFERENCE_ADVISORY_FRACTION",
    ):
        assert isinstance(getattr(readiness, name), float)
    assert readiness.ADVISORY_ONLY is True


def test_source_crop_threshold_boundary():
    # 4:3 crop to a 0.5625 portrait ratio discards 1 - 0.5625/0.75 = 0.25 (>= 0.20); a near-match does not.
    far = assess_motion_source(geometry=_geometry((1200, 900)), driving=None, output=None)
    near = assess_motion_source(geometry=_geometry((500, 880)), driving=None, output=None)
    assert "source_crop_discards_image" in _codes(far)
    assert "source_crop_discards_image" not in _codes(near)
    flagged = next(i for i in far.advisories if i.code == "source_crop_discards_image")
    assert flagged.threshold_name == "SOURCE_CROP_DISCARD_ADVISORY_FRACTION"
    assert flagged.threshold == SOURCE_CROP_DISCARD_ADVISORY_FRACTION
    assert flagged.observed is not None and flagged.observed >= flagged.threshold


def test_discard_fraction_exactly_at_the_threshold_is_flagged_and_below_is_not():
    # Choose a source whose discard is exactly 0.20: retained width = 80 of 100 at full height.
    target = (80, 100)
    at = assess_motion_source(geometry=_geometry((100, 100), target), driving=None, output=None)
    assert at.source is not None
    assert at.source.discarded_fraction == pytest.approx(SOURCE_CROP_DISCARD_ADVISORY_FRACTION)
    assert "source_crop_discards_image" in _codes(at)
    below = assess_motion_source(geometry=_geometry((95, 100), target), driving=None, output=None)
    assert below.source is not None and below.source.discarded_fraction < 0.20
    assert "source_crop_discards_image" not in _codes(below)


def test_driving_crop_orientation_aspect_and_upscale_advisories():
    portrait_source = _geometry((480, 832))
    landscape_clip = _facts(1920, 1080)
    result = assess_motion_source(
        geometry=portrait_source, driving=landscape_clip, output=OUTPUT, consumption=VERIFIED
    )
    codes = _codes(result)
    assert {"orientation_mismatch", "aspect_ratio_differs", "driving_crop_discards_video"} <= set(
        codes
    )
    assert result.driving is not None
    # 16:9 clip centre-cropped to 0.577: keeps 0.577/1.778 of the width, so discards ~67.5%.
    assert result.driving.discarded_fraction == pytest.approx(
        1 - (480 / 832) / (1920 / 1080), abs=1e-6
    )
    assert result.driving.aspect_difference_fraction == pytest.approx(
        abs(480 / 832 - 1920 / 1080) / (1920 / 1080)
    )
    small = assess_motion_source(
        geometry=portrait_source, driving=_facts(240, 416), output=OUTPUT, consumption=VERIFIED
    )
    assert "driving_video_upscaled" in _codes(small)  # 2.0x >= 1.5x
    matching = assess_motion_source(
        geometry=portrait_source, driving=_facts(480, 832), output=OUTPUT, consumption=VERIFIED
    )
    assert _codes(matching) == []


def test_aspect_and_upscale_and_fps_thresholds_report_their_names():
    result = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(1920, 1080, fps=60.0, frames=120),
        output=OUTPUT,
        consumption=VERIFIED,
    )
    by_code = {item.code: item for item in result.advisories}
    assert (
        by_code["aspect_ratio_differs"].threshold_name
        == "ASPECT_RATIO_DIFFERENCE_ADVISORY_FRACTION"
    )
    assert by_code["aspect_ratio_differs"].threshold == ASPECT_RATIO_DIFFERENCE_ADVISORY_FRACTION
    assert (
        by_code["driving_crop_discards_video"].threshold == DRIVING_CROP_DISCARD_ADVISORY_FRACTION
    )
    assert by_code["driving_fps_differs"].threshold_name == "FPS_DIFFERENCE_ADVISORY_FRACTION"
    assert by_code["driving_fps_differs"].threshold == FPS_DIFFERENCE_ADVISORY_FRACTION
    small = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(240, 416),
        output=OUTPUT,
        consumption=VERIFIED,
    )
    flagged = next(i for i in small.advisories if i.code == "driving_video_upscaled")
    assert flagged.threshold == DRIVING_UPSCALE_ADVISORY_FACTOR
    assert flagged.observed == pytest.approx(2.0)


def test_fps_threshold_boundary_is_ten_percent_of_the_output_rate():
    def codes_for(fps: float) -> list[str]:
        return _codes(
            assess_motion_source(
                geometry=_geometry((480, 832)),
                driving=_facts(480, 832, fps=fps, frames=41),
                output=OUTPUT,
                consumption=VERIFIED,
            )
        )

    assert "driving_fps_differs" not in codes_for(24.0)
    assert "driving_fps_differs" not in codes_for(26.0)  # 8.3 % apart
    assert "driving_fps_differs" in codes_for(26.4)  # exactly 10 % apart
    assert "driving_fps_differs" in codes_for(30.0)


def test_exif_rotation_is_stated_as_a_measured_fact():
    result = assess_motion_source(
        geometry=_geometry((400, 700), stored=(700, 400), exif=6), driving=None, output=None
    )
    note = next(item for item in result.advisories if item.code == "source_exif_rotated")
    assert "stored 700x400" in note.message and "400x700" in note.message
    assert note.basis == readiness.BASIS_MEASURED


def test_rotated_driving_video_uses_display_orientation():
    result = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(1080, 1920, rotation=1),  # stored landscape, displayed portrait? 1920x1080
        output=OUTPUT,
        consumption=VERIFIED,
    )
    assert result.driving is not None and result.driving.orientation == "landscape"
    assert "orientation_mismatch" in _codes(result)


def test_no_inputs_yield_no_claims():
    result = assess_motion_source(geometry=None, driving=None, output=None)
    assert result.source is None and result.driving is None and result.timing is None
    assert result.advisories == () and result.advisory_only is True


# ------------------------------------------------------------------ timing: verified vs unknown


def test_verified_timing_states_frames_used_and_speed():
    longer = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(fps=30.0, frames=90),
        output=OUTPUT,
        consumption=VERIFIED,
    )
    timing = longer.timing
    assert timing is not None and timing.consumption_known is True
    assert (
        timing.driving_frames_used,
        timing.driving_frames_unused,
        timing.last_frame_held_for,
    ) == (
        41,
        49,
        0,
    )
    assert timing.playback_speed_vs_original == pytest.approx(24 / 30)
    assert "driving_longer_than_output" in _codes(longer)
    assert "driving_fps_differs" in _codes(longer)

    shorter = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(fps=24.0, frames=30),
        output=OUTPUT,
        consumption=VERIFIED,
    )
    assert shorter.timing is not None and shorter.timing.last_frame_held_for == 11
    assert "driving_shorter_than_output" in _codes(shorter)


def test_estimated_frame_counts_are_worded_as_estimates():
    result = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(fps=24.0, frames=30, basis="estimated"),
        output=OUTPUT,
        consumption=VERIFIED,
    )
    message = next(i for i in result.advisories if i.code == "driving_shorter_than_output").message
    assert "about 30" in message and result.timing is not None
    assert result.timing.driving_frames_basis == "estimated"


def test_unverified_workflow_timing_is_unknown_not_invented():
    result = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(fps=30.0, frames=90),
        output=OUTPUT,
        consumption=UNVERIFIED,
    )
    timing = result.timing
    assert timing is not None and timing.consumption_known is False
    assert timing.driving_frames_used is None and timing.driving_frames_unused is None
    assert timing.last_frame_held_for is None and timing.playback_speed_vs_original is None
    assert "unknown" in timing.consumption_note
    assert "driving_longer_than_output" not in _codes(result)
    fps_note = next(i for i in result.advisories if i.code == "driving_fps_differs")
    assert "unknown" in fps_note.message and "original speed" not in fps_note.message


def test_unknown_driving_facts_leave_timing_unknown():
    result = assess_motion_source(
        geometry=_geometry((480, 832)),
        driving=_facts(fps=None, frames=None),
        output=OUTPUT,
        consumption=VERIFIED,
    )
    timing = result.timing
    assert timing is not None
    assert timing.driving_frames is None and timing.driving_fps is None
    assert timing.driving_frames_used is None and timing.playback_speed_vs_original is None


def test_variable_frame_rate_is_noted_as_reported_metadata():
    result = assess_motion_source(
        geometry=None, driving=_facts(variable=True), output=OUTPUT, consumption=VERIFIED
    )
    note = next(i for i in result.advisories if i.code == "variable_frame_rate_suspected")
    assert note.basis == readiness.BASIS_METADATA


# ------------------------------------------------------------------ verified runtime semantics


@pytest.mark.parametrize(
    ("workflow_id", "version", "verified"),
    [
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_BASELINE_VERSION, True),
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_CONTROLS_VERSION, True),
        (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION, True),
        (WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_RUNTIME_VERSION, False),  # no driving video
        (TI2V_ID, "1.1.0", False),
    ],
)
def test_driving_frame_consumption_is_decided_from_the_spec(workflow_id, version, verified):
    assert driving_frame_consumption(_spec(workflow_id, version)).verified is verified


def test_changed_graph_or_unknown_revision_is_not_verified():
    spec = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION)
    assert driving_frame_consumption(spec).verified is True

    def variant(mutate) -> Any:
        defaults = copy.deepcopy(dict(spec.backend_defaults))
        mutate(defaults)
        return dataclasses.replace(spec, backend_defaults=defaults)

    seeks = variant(lambda d: d["prompt_template"]["10"]["inputs"].update(video_frame_offset=4))
    assert driving_frame_consumption(seeks).verified is False

    def add_resampler(d):
        d["prompt_template"]["24"] = {
            "class_type": "SomeFrameRateConverter",
            "inputs": {"images": ["19", 0], "fps": 24},
        }
        d["prompt_template"]["20"]["inputs"]["input"] = ["24", 0]

    assert driving_frame_consumption(variant(add_resampler)).verified is False
    unknown_revision = variant(lambda d: d["provenance"].update(comfyui_revision="0" * 40))
    result = driving_frame_consumption(unknown_revision)
    assert result.verified is False and "revision" in result.reason
    no_graph = variant(lambda d: d.pop("prompt_template"))
    assert driving_frame_consumption(no_graph).verified is False


def test_verified_revisions_are_the_catalog_provenance_revisions():
    seen = set()
    for spec in REGISTRY.list_specs_for_backend("comfy"):
        provenance = (spec.backend_defaults or {}).get("provenance") or {}
        revision = provenance.get("comfyui_revision")
        if revision and "pose_video" in spec.declared_input_names:
            seen.add(revision)
            if revision == COMFY_048_REVISION:
                # VIDEO-0482-DRIVE-TIMING compared the Animate-2 source on v0.48.2 and
                # VIDEO-0482-CANNY-TIMING the Canny path, so every v0.48.2 driven version is verified.
                assert driving_frame_consumption(spec).verified, spec.registry_key
    assert COMFY_048_REVISION in VERIFIED_POSE_FRAME_CONSUMPTION_REVISIONS
    assert seen == set(VERIFIED_POSE_FRAME_CONSUMPTION_REVISIONS)


def test_pinned_node_source_semantics_when_a_checkout_is_supplied():
    """Optional: re-read the node source the verified rule claims (set STABLENEW_VID196_COMFY_SOURCE)."""

    root = os.environ.get("STABLENEW_VID196_COMFY_SOURCE")
    if not root:
        pytest.skip("STABLENEW_VID196_COMFY_SOURCE is not set")
    source = (Path(root) / "comfy_extras" / "nodes_wan.py").read_text(encoding="utf-8")
    block = source[source.index("class WanAnimate2ToVideo") :]
    for statement in (
        "pose_video = pose_video[video_frame_offset:]",
        "pose_video[:length]",
        "hold the last frame",
        "pose_video.shape[0] < length",
    ):
        assert statement in block, statement
    revision = subprocess.run(
        ["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert revision in VERIFIED_POSE_FRAME_CONSUMPTION_REVISIONS


# ------------------------------------------------------------------ guidance (D)


def _by_topic(result) -> dict[str, list]:
    return {topic.key: list(topic.points) for topic in result.topics}


def test_every_registered_workflow_gets_the_right_mode():
    modes = {
        (spec.workflow_id, spec.workflow_version): guidance_mode(spec)
        for spec in REGISTRY.list_specs_for_backend("comfy")
    }
    assert {m for (wid, _v), m in modes.items() if wid == TI2V_ID} == {MODE_WAN22_PROMPT}
    assert {m for (wid, _v), m in modes.items() if wid == WAN_ANIMATE2_PROMPT_ID} == {
        MODE_ANIMATE2_PROMPT
    }
    assert {m for (wid, _v), m in modes.items() if wid == WAN_ANIMATE2_DRIVE_ID} == {
        MODE_ANIMATE2_DRIVING
    }


def test_each_mode_explains_subject_camera_and_identity_separately():
    for workflow_id in (TI2V_ID, WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_DRIVE_ID):
        result = motion_guidance(_spec(workflow_id, "1.2.0" if workflow_id != TI2V_ID else "1.2.0"))
        assert result.supported is True and result.title and result.summary
        assert [t.key for t in result.topics] == [TOPIC_SUBJECT, TOPIC_CAMERA, TOPIC_IDENTITY]
        assert all(topic.points for topic in result.topics)


def test_gesture_improvement_is_separated_from_unresolved_locomotion():
    wan22 = _by_topic(motion_guidance(_spec(TI2V_ID, "1.2.0")))[TOPIC_SUBJECT]
    assert any(p.basis == BASIS_TESTED and "gesture" in p.text for p in wan22)
    unresolved = [p for p in wan22 if p.basis == BASIS_UNRESOLVED]
    assert unresolved and "Walking or stepping was not delivered" in unresolved[0].text
    assert (
        "not proof" in unresolved[0].text
        or "unresolved rather than ruled out" in unresolved[0].text
    )

    animate = _by_topic(motion_guidance(_spec(WAN_ANIMATE2_DRIVE_ID, "1.2.0")))[TOPIC_SUBJECT]
    unresolved = [p for p in animate if p.basis == BASIS_UNRESOLVED]
    assert unresolved and "unresolved" in unresolved[0].text
    assert any("PR-VID-192" in ref for ref in unresolved[0].evidence)


def test_guidance_follows_the_controls_the_version_actually_exposes():
    old = motion_guidance(_spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_BASELINE_VERSION))
    new = motion_guidance(_spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION))
    old_text = " ".join(p.text for t in old.topics for p in t.points)
    new_text = " ".join(p.text for t in new.topics for p in t.points)
    assert "no separate Motion Prompt" in old_text
    assert "Motion Prompt feeds the pose branch" in new_text
    assert "Reference Image Strength 1.3" not in old_text  # control not exposed by 1.0.0
    assert "Reference Image Strength 1.3" in new_text

    prompt_mode = motion_guidance(_spec(WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_RUNTIME_VERSION))
    subject = _by_topic(prompt_mode)[TOPIC_SUBJECT]
    assert any(p.basis == BASIS_RUNTIME and "pose branch is skipped" in p.text for p in subject)
    assert any(p.basis == BASIS_UNTESTED for p in subject)  # prompt-mode motion is uncharacterised
    baseline = motion_guidance(_spec(WAN_ANIMATE2_PROMPT_ID, WAN_ANIMATE2_BASELINE_VERSION))
    assert "no reference-strength control" in " ".join(
        p.text for p in _by_topic(baseline)[TOPIC_IDENTITY]
    )


def test_timing_claim_in_guidance_matches_the_verification_state():
    spec = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION)
    verified_text = " ".join(p.text for p in _by_topic(motion_guidance(spec))[TOPIC_SUBJECT])
    assert "with no frame-rate conversion" in verified_text
    defaults = copy.deepcopy(dict(spec.backend_defaults))
    defaults["provenance"]["comfyui_revision"] = "f" * 40
    unverified_spec = dataclasses.replace(spec, backend_defaults=defaults)
    unverified_text = " ".join(
        p.text for p in _by_topic(motion_guidance(unverified_spec))[TOPIC_SUBJECT]
    )
    assert "not verified" in unverified_text
    assert "with no frame-rate conversion" not in unverified_text


def test_unknown_workflows_get_an_honest_unsupported_state():
    spec = _spec(TI2V_ID, "1.2.0")
    defaults = copy.deepcopy(dict(spec.backend_defaults))
    defaults["workflow_family"] = "some_future_family"
    other = dataclasses.replace(spec, backend_defaults=defaults)
    result = motion_guidance(other)
    assert guidance_mode(other) == MODE_UNSUPPORTED
    assert result.supported is False and result.topics == () and result.tested_wording == ()
    assert "no accepted evidence" in result.summary.lower()
    projection = motion_readiness_projection(other)
    assert projection["guidance"]["supported"] is False


def test_guidance_is_a_pure_projection_that_never_sees_or_changes_prompts():
    # The only input is the spec: there is structurally no prompt to edit, append or replace.
    assert list(inspect.signature(motion_guidance).parameters) == ["spec"]
    assert list(inspect.signature(motion_readiness_projection).parameters) == ["spec"]
    spec = _spec(WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION)
    before = json.dumps(spec.to_dict(), sort_keys=True, default=str)
    first = motion_readiness_projection(spec)
    second = motion_readiness_projection(spec)
    assert first == second  # deterministic
    assert json.dumps(spec.to_dict(), sort_keys=True, default=str) == before  # spec untouched
    assert "never edits" in first["guidance"]["prompt_policy"]
    # plain data: JSON serialisable, so nothing live leaks through the controller projection
    json.dumps(first)


def test_tested_wording_is_reference_text_from_accepted_evidence_only():
    result = motion_guidance(_spec(TI2V_ID, "1.2.0"))
    labels = [item.label for item in result.tested_wording]
    assert labels == ["One-line gesture", "Structured gesture", "Structured locomotion"]
    assert all("PR-VID-150" in item.evidence for item in result.tested_wording)
    assert motion_guidance(_spec(WAN_ANIMATE2_DRIVE_ID, "1.2.0")).tested_wording == ()


# ------------------------------------------------------------------ structural isolation


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_advisory_modules_are_not_reachable_from_submission_or_admission_paths():
    root = Path(__file__).resolve().parents[2] / "src"
    readiness_modules = {
        "src.video.motion_source_readiness",
        "src.video.workflow_motion_guidance",
        "src.video.driving_video_inspection",
    }
    for relative in (
        "video/video_workflow_njr_builder.py",
        "video/video_workflow_experiment.py",
        "video/video_workflow_batch.py",
        "video/workflow_controls.py",
        "video/workflow_frame_count.py",
        "video/comfy_workflow_backend.py",
        "video/workflow_catalog.py",
        "video/workflow_catalog_wan_animate2.py",
        "video/video_workflow_intent.py",
    ):
        assert not (_imports(root / relative) & readiness_modules), relative


def test_readiness_modules_do_not_import_gui_queue_or_nrj_layers():
    root = Path(__file__).resolve().parents[2] / "src" / "video"
    forbidden = re.compile(r"^src\.(gui|queue|controller|pipeline\.job_models_v2|history|learning)")
    for name in (
        "motion_source_readiness.py",
        "workflow_motion_guidance.py",
        "driving_video_inspection.py",
    ):
        offending = [module for module in _imports(root / name) if forbidden.match(module)]
        assert offending == [], (name, offending)


def test_registered_workflow_versions_and_graphs_are_unchanged():
    """Digests recorded from the unmodified catalog at ``main`` (aed19b81).

    TI2V-5B 1.2.0 was re-recorded by PR-VID-GOV-316 (promotion to ``approved``): only its governance
    state, display name, description and notes changed; its graph digest is pinned separately in
    ``test_pr_comfy_runtime_100_workflow_versions.py``.

    Wan-Move 1.0.0 was re-recorded by MOVE-81 (2026-12-21): its length maximum went from 81 to 121 with an advisory
    above 81. It is hidden, experimental and has never run, so no job froze the old envelope.

    Every A14B entry was re-recorded on 2026-12-13: the owner raised its free-RAM warning from 16 to 20 GB
    (``min_available_ram_gb``); nothing else in those specs moved.
    """

    expected = {
        # VID-CAND-382 experimental eval candidates, pinned from their first registration.
        "hunyuan_video15_i2v_480p_12step_v1@1.0.0": "e5bce29663a3b165010d7e9bb1c36f46230012262b697001f1b6d289df8e0bc7",
        "hunyuan_video15_i2v_480p_8step_v1@1.0.0": "bdab3e71debe7ee6692a8497aaaab260ea6ba35261d0f8a6f99f8be7a58e11d2",
        # VID-CAND-LTX25 experimental eval candidates, pinned from their first registration.
        # LTX-CONTROL-1: the LTX-2.5 start-and-end-image workflow, pinned from its first registration.
        "ltx25_distilled_flf_v1@1.0.0": "6f81aa81e261676fc323c84a9ffa881a7e894dcc049a49c9635db8a422e10748",
        "ltx25_distilled_i2v_audio_v1@1.0.0": "9d78204082febd1a9e2278f99a5ad8e4ef1d35683ede3c1d27c9eb6fe26ed75b",
        # 1.0.1: the same graph, reworded licence warning (owner, 2026-11-28).
        "ltx25_distilled_i2v_audio_v1@1.0.1": "fc22f2308eb4fd5548c361a822397311733c3bc6271b4bd5a514d82080a4af49",
        "ltx25_distilled_flf_v1@1.2.0": "b1679c66e3a780ed3ceb7724187c76ebd05f7c8b9c929c983ac0d9dc0ad0460e",
        "ltx25_distilled_i2v_audio_v1@1.3.0": "aa209e43f4a5ce6fbf5c3e57447f5f46216f2d9860baf183be8c528f382d4603",
        "ltx25_distilled_i2v_v1@1.3.0": "6a90c5e584c63870afc26ed2a8c81ca97a2a4d2cf3695107223540c6c542460e",
        "ltx25_distilled_i2v_audio_v1@1.1.0": "6803cf4c0e78f6d4abbb2f11ea73c5c07e6903bb238383640491806ef19b0acb",
        "ltx25_distilled_i2v_v1@1.0.0": "75ae2820eae37c71d4c39c910e73199c1ba67bfdba6044bf1f27820c932b7de0",
        "ltx25_distilled_i2v_v1@1.0.1": "1e04323cd68b564819287d923f76ccc4d2c01b36520cc224459227d2b0effbe0",
        "ltx25_distilled_i2v_v1@1.1.0": "1511e9e225670bbf45459b111533efd92aec78002104e23dbb3ec6f07a12e1f5",
        "wan22_fun_control_5b_canny_i2v_v1@1.0.0": "8882daeda0571cc4cc00cf6d96e6a4fff25411a571f62626dd5bfc87389beac5",
        # Trial: the identical 1.0.0 graph; only the resource policy (VRAM floor instead of a hard refusal) differs.
        "wan22_fun_control_5b_canny_i2v_v1@1.1.0": "ed7b2ec74ff8971a3276d8510be0e28b47a19754b5cc115bdb1493b91640fed9",
        # FUN-POSE: the pose-map trial beside the Canny workflow (a separate id; the Canny entries above are unchanged).
        "wan22_fun_control_5b_pose_i2v_v1@1.0.0": "f7c150b7694c8e373535e9041ffc6c7c693bbb549c71ebdd08caf2f3b91b2c6d",
        "wan22_i2v_a14b_4step_ck_v1@1.0.0": "907c23b6c353b8b36a58a38b961d2856e26b1d0f5a43d960b769e2a92e0c6200",
        # VID-WARM-373 changed the runtime policy only; VID-A14B-SPEED-374 raised the frame-count maximum to 121 and
        # added advisory_above 81. The graph digest is pinned separately and did not move.
        "wan22_i2v_a14b_4step_v1@1.0.0": "ed8bce7662d391e2fedf5c5577e6888df376c68697da5790633646d0a95f29de",
        # VID-A14B-SPEED-374 experimental speed arms, pinned from their first registration.
        "wan22_i2v_a14b_4step_v1@1.1.0": "7e8e920e757d1c2e4f17977eb7e420409664353454b4d1398991409e4cf6c86b",
        "wan22_i2v_a14b_4step_v1@1.2.0": "c54b2dc356f242e7ec16b5c8d84df96b287bcd3682f1c105d2fcc02cf6afaff6",
        "wan22_i2v_a14b_4step_v1@1.3.0": "7a670de17d8df9b3b7b0508838f88b76a0913d0b1926cd2372a4747c5ed140d2",
        # VID-FRAME: full-picture sizes on the 1.0.0 graph; re-pinned with A14B 1.0.0 when the default moved (2026-11-27).
        "wan22_i2v_a14b_4step_full_picture_v1@1.0.0": "f083418b88667fa79f27945d4254ae916024163b3affbcf3f853faf06847250d",
        # 2026-11-28: the CK-attention default (same graph and sizes) and the standard-attention entry.
        "wan22_i2v_a14b_4step_full_picture_v1@1.1.0": "f8049b6c2631294cbca83c1662a28d50c71ceab35f0135a4c8543a4b4cb6711b",
        "wan22_i2v_a14b_4step_full_picture_standard_v1@1.0.0": "34e1429eded5b1588d1abbed94e2c5b77cec6e7175aae9550a29b2fff863cd87",
        # V1 end frame: the start-and-end-image workflow, pinned from its first registration.
        "wan22_i2v_a14b_flf_v1@1.0.0": "e80f3f053b6d7e8ec49e8d1c081875eea2a198ea2bbb52fa51df6d240f29d41d",
        # LIM-VIDEO: 1.0.0 with the full-picture size family, pinned from its first registration.
        "wan22_i2v_a14b_flf_v1@1.1.0": "8630d8485fc2a1b00ae034d0b1041470c72c46a8006a20abaf73376fa4215f0c",
        # VID-A14B-SVI-375: the three experimental SVI 2.0 versions.
        "wan22_i2v_a14b_svi@1.0.0": "49ebec36faa0b6f7db5e513ad982ec133892aa2c63c4bd25123de5ab0d1f20a8",
        "wan22_i2v_a14b_svi@1.1.0": "b4491104e621b053f1595673a07f63c5bda1975b18f4ff0ae577a93475b0cb2c",
        "wan22_i2v_a14b_svi@1.2.0": "f0cee33053a0c4ab5d2f42367e7c7755fdbbcea23e463f7f2c91fb2f7fb27245",
        # LIM-VIDEO: 1.0.0's recipe with the full-picture size family, pinned from its first registration.
        "wan22_i2v_a14b_svi@1.3.0": "e8ea3b049abecc1eb59edd2dd0ffb7b6e3701dbc350c1ac62ebe8a272cb92ecf",
        "wan22_ti2v_5b_i2v_720p_v1@1.0.0": "00a676cfe01120df98e24d1ccebb5a14084a6cb5181f759cb0b84b5a15da766e",  # VID-CLIP-372
        # LIM-LONG: the 1.3.0 graph with 121 frames and `picker_default: false`, pinned from its first registration (re-pinned before merge).
        "wan22_ti2v_5b_i2v_v1@1.5.0": "13f1000e1449e46a2f03b0bd471bdc4ba2d0c9094917ae5b15542d032377b931",
        "wan22_ti2v_5b_i2v_v1@1.0.0": "42dac69b34130c4db06ea5dc0e91dd7b35bba2ff0c960ab24b406437adb58332",
        "wan22_ti2v_5b_i2v_v1@1.1.0": "e5821b1cf6eadf0d93e666f4a606d7540d53298cf3bfc51402393f80388fe731",
        "wan22_ti2v_5b_i2v_v1@1.2.0": "5bce60b5e7d0b233a3ddbff2225546e41b7f4415af001a0da6de443757df0bec",
        "wan22_ti2v_5b_i2v_v1@1.3.0": "61971186f6921b95427fa94c4f2c0fe2f30d180cec06839519cbd5fbaf478d18",
        "wan22_ti2v_5b_i2v_v1@1.4.0": "6f3ed73e5507e920f2fb760fdf61cce53b6511afe8ec9694085e4f5f981fb499",
        "wan_animate2_drive_i2v_v1@1.0.0": "c610171704dc2aff829a1cc7e494f3b01cff0108eb9a64ed830fedaa63f0704e",
        "wan_animate2_drive_i2v_v1@1.1.0": "75da00b523e0762d2d42e67dca30a328e99ace1175d6d7fa23041394de68d9d3",
        "wan_animate2_drive_i2v_v1@1.2.0": "57ca14d77b305beca3626fbfa5dde75144c06bb49b065807ba88666ac8f979db",
        "wan_animate2_drive_i2v_v1@1.3.0": "53635637b93be7d8ee9e053429c0b0db402f3d45752fe6b1221e0b7338b42e59",
        # LIM-LONG: the 1.3.0 graph and launch with 121 frames and `picker_default: false`, pinned from its first registration (re-pinned before merge).
        "wan_animate2_drive_i2v_v1@1.4.0": "410c69bedb6845150e05321d29f3c238b760e9835daa8ec14a21bf4ec4b6458b",
        # ANIM-LONG: the pose-cache version and the sequence-only continuation (new ids and versions; nothing earlier changed).
        "wan_animate2_drive_i2v_v1@1.5.0": "981ecc90fdbb11a96de962c2918fbf54edb6ce1921d1c909bcb066e0573cd486",
        "wan_animate2_drive_continue_i2v_v1@1.0.0": "612ed8c48f4f9eb0f2d9a33cf11f18478272acaf9ad95c1a686403bcc6d06396",
        "wan_animate2_drive_continue_i2v_v1@1.1.0": "3195b0c024cbb8954b9cb4cfba6b3271c84505fc0fcbb2984eec2194c72ac14e",
        "wan_animate2_prompt_i2v_v1@1.0.0": "fdf40c2c1c7539eafd3eb59a16fd2a4283cb0677e9548489919c178ea9a74e2d",
        "wan_animate2_prompt_i2v_v1@1.1.0": "4fc2170abcfcc83e16ea113509b8e083807dce722a051d93d9a0742de5d7d3ba",
        "wan_animate2_prompt_i2v_v1@1.2.0": "7fde86f85e8f5f3f654459ce21eb48fb95e52ac10f0758176d008a1629ef755d",
        # LIMITS-VIDEO: longer-length revisions (same graphs), pinned from their first registration.
        "ltx25_distilled_flf_v1@1.1.0": "45aa7b8d854058368d0d6a39ee72ba58e8e42638b307eb7fa78c4e832e93de41",
        "ltx25_distilled_i2v_audio_v1@1.2.0": "14b085e1949fa0409165dde476bf003fb8d22c03963a249a513cac38709e8847",
        "ltx25_distilled_i2v_v1@1.2.0": "82166cbec9de950ac29a8b73ab1826da819b60205930e439b9f4384a75876de3",
        "wan22_i2v_a14b_4step_ck_v1@1.1.0": "2935d2e7871135a2016be8783e1183fbd9f30ad2e583331358e4a3599f8d3916",
        "wan22_i2v_a14b_4step_full_picture_standard_v1@1.1.0": "08f376d95f6dfe756d44345c8fa930d6cf5a5dbb3603956163451ffcceb870ed",
        "wan22_i2v_a14b_4step_full_picture_v1@1.2.0": "18b10f989155a0a67c54bc7bbeb5ec33d522ee6184d9a32ffd620cbf7df162f8",
        "wan22_i2v_a14b_4step_v1@1.4.0": "5f303d7e2c1e27fab8675050b3fbda4faacc58da83371d1a3873a605888e53be",
        # VIDEO-03A experimental motion versions.
        "wan22_i2v_a14b_4step_v1@1.6.0": "49a97557a7decffd278cc59150007f8b2e3d28de0b82b9c9fd193618ba796ddf",
        "wan22_i2v_a14b_4step_v1@1.7.0": "581ef0ead898f8f58b9bf6041d8dc86cd41edb163ebb71b36a947a152eb6312a",
        "wan22_i2v_a14b_4step_v1@1.8.0": "5d827fef8a242792466caeddf91eccdaa8c739290eb81b4ffce4b9ac94db30e8",
        "wan22_i2v_a14b_4step_v1@1.9.0": "0c157b4d8d9b853d7b9c0e7db5849189ea9b2d8048420c433774fabcc700c901",
        "wan22_i2v_a14b_4step_v1@1.10.0": "a303efe7e6b7cab740d08b913ad0bfe2efe87cdb12859d8ca02b3ad1d1b7e058",  # VIDEO-06A
        "wan22_i2v_a14b_4step_v1@1.11.0": "dfb5b09a60deb7b7bfc57b731a36dd01a4a7ba6d9294600bc5afe7c53d32d200",
        # VIDEO-10A-PHONE-REST: only the wording changed ("drag video" to "drag clip" in labels and help);
        # the graph, models and readiness floors did not.
        "wan22_i2v_a14b_4step_v1@1.12.0": "8203d228efc74b3646cea7598e21c1c48657c2c71492f0b5461cb7e5627e6856",  # VIDEO-10A
        "wan22_i2v_a14b_4step_v1@1.13.0": "cbf4500dec1cc85bc65395bb56dfe6d56efe618ad507f895f4fe374321032394",  # VIDEO-LIMITS-A14B-OLD
        "wan22_i2v_a14b_4step_v1@1.14.0": "f332dbc5be7c757727ec6249b2f2bb753e7bd7fe6ab2c05acac92219bdc6a922",  # VIDEO-LIMITS-A14B-OLD
        "wan22_i2v_a14b_4step_v1@1.15.0": "d8e329b7ce8bdbdfed962234e4ed405f523cdc57d9688e8a232d1f72496f01e0",  # VIDEO-05A
        "wan22_i2v_a14b_4step_v1@1.16.0": "c88f8085a218f5f44fd5efbd0ba27c6eefa34045950df01d95555324976c2514",  # WAN-THREE-PASS-CLEAN
        "wan22_i2v_a14b_flf_v1@1.2.0": "2fdbce329103f522fa8d86755b4b4b682630fb4be1b5d4147da52cdd9a0f2d67",
        "wan22_i2v_a14b_svi@1.4.0": "53ada9d04d801577db20022cd30971ef4172c770ba3e277f3282f2ec07185128",
        "wan22_ti2v_5b_i2v_720p_v1@1.1.0": "31817bf45137e9eb91fb8b62f2305b150eb48bf8d04b157c8bad21e23a8325da",
        # KEEPWARM-TI2V (2026-12-18): 1.6.0 and the revisions built on it (1.7.0, 1.8.0) gained keep_warm_between_jobs_seconds=120.
        "wan22_ti2v_5b_i2v_v1@1.6.0": "f84a98fe6583b876e87101222782efd4bd5a9cf5e59ddbdf15fe7e0324a25b10",
        "wan_animate2_prompt_i2v_v1@1.3.0": "511f75856520132e0353c101dc808af5117801935bcad93b7d094f5861923d8a",
        # VIDEO-01: experimental v0.48.2 copies, pinned from their first registration.
        "wan22_fun_control_5b_canny_i2v_v1@1.2.0": "cefb06fb75390bf027ba3e2cabbf1f537407722fdb5934f1fa5ecbaed620cd1b",
        "wan22_fun_control_5b_canny_i2v_v1@1.3.0": "e1744d70fb508b3e4f10aa67566b7774bc3bd2ea660d0e343f70ffbf9642351b",
        # VIDEO-02: the v0.48.2 copies that ran were re-recorded; only their qualification provenance and
        # governance notes changed (graphs, files and governance state did not).
        "wan22_i2v_a14b_4step_ck_v1@1.2.0": "9242f36a85d8cb0168175bc4a37e03db0405180f7974065e918daa6c36166b76",
        "wan21_magref_i2v_v1@1.0.0": "d09e14dfd35422fbddf5261a1403fa96f823db1f4170ad4699f5c60e1c3cb55b",  # VIDEO-07A
        "wan21_wanmove_i2v_v1@1.0.0": "4354080df11f750b37777787fc8ca99234c93482fab61793ed1a956c1a588ac8",
        "wan22_i2v_a14b_4step_full_picture_standard_v1@1.2.0": "b023b16fed95002950ab8d8e9831e9ff5ef9a8869721ea9b3cb227b6ba3b0a57",
        "wan22_i2v_a14b_4step_full_picture_v1@1.3.0": "e14616d6be428b6b5f0880db4e28eba37c66cee4ee335073d561351bfe96854c",
        "wan22_i2v_a14b_4step_v1@1.5.0": "57ac0ab7c197979dd7e167467219d3add9517157107fb6031d6dee04e44ec963",
        "wan22_i2v_a14b_flf_v1@1.3.0": "5728f537366aec8f4a8e79626bacba03c02da5b28a4a6be5502f446e9b5765d4",
        "wan22_i2v_a14b_svi@1.5.0": "c3c9f84e810d46955674aaca45215b617ef8f52ef75cdd8e51f9506a4f4654a3",
        "wan22_ti2v_5b_i2v_720p_v1@1.2.0": "f15c40e887e45f44f607689a4271b3181325e9f3c13760bb3ce0587f76ba0d84",
        "wan22_ti2v_5b_i2v_v1@1.7.0": "da20eba80422b823e409764f93d5a30e9516b5e975bd456e6bac374ede230c48",
        "wan22_ti2v_5b_i2v_v1@1.8.0": "f178e2614fb3c53558f02dc392457560011ee19f2be95659f43796253896a8da",
        # VIDEO-ADAPT-130: direct-video graph experiment (a new version; no older one changed).
        "wan22_ti2v_5b_i2v_v1@1.9.0": "813789be7883603b4a08f644e92bd45fb70659d43d5050627922a369b78a266e",
        "wan_animate2_drive_continue_i2v_v1@1.2.0": "228711e9b90c3287c7b8960c83e3876e33b90e097f2eaa4ce278ec476c5b7501",
        "wan_animate2_drive_continue_i2v_v1@1.3.0": "c462f66e40c7b43c5380da683e3abc695c4dde6c6baca83b136c14bec6f43535",
        "wan_animate2_drive_i2v_v1@1.6.0": "26852d8f6bc4a64b6212a82eecf0f1826662a613e6d0fca17f21ae616facf217",
        "wan_animate2_drive_i2v_v1@1.7.0": "816334d00f6834c0a0b54ad07eee9122a9c393b1c77e1da81ba668bec1781a95",
        # ANIMATE2-FRAMES-OUT: pinned from their first registration.
        "wan_animate2_drive_i2v_v1@1.8.0": "f35027dba8b93dc673914001a775a7af24d89645d039f4607313703389a0f5f9",
        "wan_animate2_drive_i2v_v1@1.9.0": "aa762688880410e65461c5576fe66b96e3eb2d3d93c9cf11578f61fa59d9c238",
        "wan_animate2_prompt_i2v_v1@1.4.0": "b322c566e0a220d7f930589aa2c31c240bc8f55b7c03420e9ede000d7b62c254",
        "wan_animate2_prompt_i2v_v1@1.5.0": "6ae0d29c3efa7787cdd9227b0b0c3192f18e99dda2193b0a69d815ea5ff2eb4e",
        # UNI3C-MORE-MOVES: pinned from its first registration.
        "wan22_i2v_a14b_camera_v1@1.0.0": "c76f9942dab7cafe278a9eabd07c92bb26d1a040198a09e79320989da1974874",
    }
    actual = {}
    for spec in REGISTRY.list_specs_for_backend("comfy"):
        payload = json.dumps(spec.to_dict(), sort_keys=True, separators=(",", ":"), default=str)
        actual[f"{spec.workflow_id}@{spec.workflow_version}"] = hashlib.sha256(
            payload.encode()
        ).hexdigest()
    assert actual == expected
