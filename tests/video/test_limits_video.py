"""LIMITS-VIDEO: approved video limits run with a warning on new workflow versions; the rest refuse as before.

CPU-only: the catalog, the frame count rules, the size rules and the real NJR builder.  No Comfy, GPU or network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.video_workflow_controller import VideoWorkflowController
from src.pipeline.policy_warnings import accepted_warning_records
from src.video.ltx25_loras import LTX25_LORA_VERSIONS
from src.video.motion_presets import (
    INTENT_PROMPT_ONLY,
    preset_by_label,
    preset_labels,
    preset_suggestions,
)
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.workflow_catalog_limit_revisions import LIMIT_REVISIONS, VIDEO_FRAME_GUARD
from src.video.workflow_frame_count import (
    frame_count_advisory,
    frame_count_policy,
    parse_frame_count,
)
from src.video.workflow_registry import (
    OWNER_PICKER_VERSIONS,
    build_default_workflow_registry,
    latest_spec_per_workflow,
)
from src.video.workflow_source_preparation import resolve_declared_target
from src.video.workflow_tasks import FIELD_LENGTH
from src.video.workflow_warnings import CODE_VIDEO_LENGTH_NOT_RUN, length_not_run_warning

#: VIDEO-LORA-LTX25: the newest LTX versions copy their limit revision and add a LoRA slot.
_LORA_VERSIONS = {wid: new for wid, _base, new in LTX25_LORA_VERSIONS}

REGISTRY = build_default_workflow_registry()
TI2V = ("wan22_ti2v_5b_i2v_v1", "1.6.0")
PROMPT = ("wan_animate2_prompt_i2v_v1", "1.3.0")


def _spec(workflow_id: str, version: str) -> Any:
    return REGISTRY.get(workflow_id, version, allow_experimental=True)


def _ids(revision: Any) -> str:
    return f"{revision.workflow_id}@{revision.version}"


@pytest.mark.parametrize("revision", LIMIT_REVISIONS, ids=_ids)
def test_a_length_above_the_old_cap_is_admitted_and_warns(revision) -> None:
    old = _spec(revision.workflow_id, revision.base_version)
    new = _spec(revision.workflow_id, revision.version)
    old_cap = frame_count_policy(old)["maximum"]
    step = frame_count_policy(new)["step"]
    above_old = old_cap + step
    if above_old > revision.maximum:
        pytest.fail("the revision does not raise the cap")

    assert parse_frame_count(new, above_old) == above_old
    assert parse_frame_count(new, revision.maximum) == revision.maximum
    longest_run = length_not_run_warning(new, revision.run_up_to)
    assert longest_run is None
    warning = length_not_run_warning(new, revision.run_up_to + step)
    assert warning is not None and warning.code == CODE_VIDEO_LENGTH_NOT_RUN
    assert f"longer than {revision.run_up_to} frames has been run" in warning.why


@pytest.mark.parametrize("revision", LIMIT_REVISIONS, ids=_ids)
def test_what_is_kept_still_refuses_and_the_published_version_is_unchanged(revision) -> None:
    old = _spec(revision.workflow_id, revision.base_version)
    new = _spec(revision.workflow_id, revision.version)
    policy = frame_count_policy(new)
    step = policy["step"]

    for refused in (revision.maximum + step, policy["default"] + 1):  # over the guard; off grid
        with pytest.raises(ValueError, match=f"cannot generate {refused} frames"):
            parse_frame_count(new, refused)
    old_cap = frame_count_policy(old)["maximum"]
    with pytest.raises(ValueError, match="cannot generate"):
        parse_frame_count(old, old_cap + step)  # a stored job is judged by its own version
    assert length_not_run_warning(old, old_cap) is None
    assert new.governance_state == old.governance_state
    assert new.pinned_revision == f"catalog:{revision.workflow_id}@{revision.version}"


def test_the_guard_and_the_measured_lengths() -> None:
    assert VIDEO_FRAME_GUARD == 241
    assert length_not_run_warning(_spec(*TI2V), 121) is None  # run on 2026-12-08
    assert length_not_run_warning(_spec(*TI2V), 125) is not None
    assert "Longer than 81 frames" in frame_count_advisory(frame_count_policy(_spec(*TI2V)), 85)
    assert length_not_run_warning(_spec(*PROMPT), 85) is not None
    with pytest.raises(ValueError, match="cannot generate 125 frames"):
        parse_frame_count(_spec(*PROMPT), 125)


@pytest.mark.parametrize(
    ("workflow_id", "version", "frames"),
    [
        ("wan22_fun_control_5b_canny_i2v_v1", "1.1.0", 53),
        ("wan_animate2_drive_i2v_v1", "1.4.0", 125),
    ],
)
def test_the_lengths_left_to_a_gpu_test_still_refuse(workflow_id, version, frames) -> None:
    with pytest.raises(ValueError, match=f"cannot generate {frames} frames"):
        parse_frame_count(_spec(workflow_id, version), frames)


def test_the_picker_offers_each_revision() -> None:
    offered = {
        spec.workflow_id: spec.workflow_version
        for spec in latest_spec_per_workflow(
            build_default_workflow_registry().list_offerable_specs("comfy")
        )
    }
    for revision in LIMIT_REVISIONS:
        # COMFY-0482-PICKER: a workflow with a run 0.48.2 copy offers the copy (made from this revision).
        expected = _LORA_VERSIONS.get(revision.workflow_id) or OWNER_PICKER_VERSIONS.get(
            revision.workflow_id, revision.version
        )
        assert offered[revision.workflow_id] == expected, revision.workflow_id


@pytest.mark.parametrize(
    "identity",
    [("wan22_i2v_a14b_4step_v1", "1.4.0"), ("wan22_i2v_a14b_4step_ck_v1", "1.1.0")],
    ids=["base", "ck"],
)
def test_a_square_source_stays_square_on_the_two_sizes_ids(identity) -> None:
    policy = dict(_spec(*identity).backend_defaults["source_preparation"])
    target = resolve_declared_target(policy, 1024, 1024)[1]
    assert (target["width"], target["height"]) == (624, 624)
    old = dict(_spec(identity[0], "1.0.0").backend_defaults["source_preparation"])
    old_target = resolve_declared_target(old, 1024, 1024)[1]
    assert (old_target["width"], old_target["height"]) == (480, 832)


@pytest.mark.parametrize(("frames", "warned"), [(121, False), (161, True)])
def test_the_built_job_carries_the_length_warning(tmp_path: Path, frames, warned) -> None:
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(tmp_path / "output"),
    )
    source = tmp_path / "start.png"
    Image.new("RGB", (480, 832), "navy").save(source)
    form = {
        "workflow_id": TI2V[0],
        "workflow_version": TI2V[1],
        "prompt": "turns toward the camera",
        "seed": "7",
        "frame_count": frames,
    }

    built = builder.build_job(form, builder.freeze_inputs(str(source), form))

    codes = [item["code"] for item in accepted_warning_records(built.njr.extra_metadata)]
    assert (CODE_VIDEO_LENGTH_NOT_RUN in codes) is warned


def test_motion_presets_keep_the_lengths_they_had_while_the_form_offers_more() -> None:
    controller = VideoWorkflowController(
        app_controller=SimpleNamespace(job_service=SimpleNamespace(), output_dir="out")
    )
    records = {record["workflow_id"]: record for record in controller.list_workflow_specs()}
    checked = 0
    for revision in LIMIT_REVISIONS:
        record = records[revision.workflow_id]
        old_cap = frame_count_policy(_spec(revision.workflow_id, revision.base_version))["maximum"]
        assert record["workflow_version"] == (
            _LORA_VERSIONS.get(revision.workflow_id)
            or OWNER_PICKER_VERSIONS.get(revision.workflow_id, revision.version)
        )
        assert record["frame_count"]["choices"][-1]["frames"] == revision.maximum > old_cap
        for label in preset_labels():
            preset = preset_by_label(label)
            if preset is None:  # the "no preset" entry
                continue
            found, _notes = preset_suggestions(preset, INTENT_PROMPT_ONLY, record)
            if FIELD_LENGTH in found:
                checked += 1
                assert found[FIELD_LENGTH].value <= old_cap, (revision.workflow_id, label)
    assert checked


@pytest.mark.parametrize("version", ["1.6.0", "1.7.0", "1.8.0"])
def test_ti2v_5b_keeps_the_owned_runtime_warm_120_seconds(version: str) -> None:
    """KEEPWARM-TI2V (E1): 1.6.0 and the revisions built on it keep ComfyUI up 120 s; older versions are untouched."""

    policy = REGISTRY.get(
        "wan22_ti2v_5b_i2v_v1", version, allow_experimental=True
    ).backend_defaults["runtime_policy"]
    assert policy == {
        "release_owned_runtime_after_job": True,
        "keep_warm_between_jobs_seconds": 120,
    }
    older = REGISTRY.get("wan22_ti2v_5b_i2v_v1", "1.3.0", allow_experimental=True).backend_defaults[
        "runtime_policy"
    ]
    assert older == {"release_owned_runtime_after_job": True}
