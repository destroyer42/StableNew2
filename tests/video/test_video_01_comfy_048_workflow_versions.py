"""VIDEO-01 part B: the v0.48.2 versions add an identity and change nothing that is chosen by default."""

from __future__ import annotations

from dataclasses import asdict

import pytest

from src.video import workflow_registry
from src.video.storyboard_motion import MotionTake, new_take_workflow
from src.video.wan_helper_loras import HELPER_WORKFLOWS
from src.video.workflow_catalog_comfy_048 import (
    COMFY_048_OWNER_APPROVED,
    COMFY_048_REVISION,
    COMFY_048_VALIDATED,
    COMFY_048_VERSION,
    COMFY_048_VERSIONS,
)
from src.video.workflow_catalog_wan_animate2 import (
    CACHE_VARIANTS,
    CONTINUATION_OF,
    cache_variant,
    continuation_workflow,
    is_cache_version,
)
from src.video.workflow_launch_attention import launch_attention
from src.video.workflow_registry import (
    WorkflowLookupError,
    build_default_workflow_registry,
    latest_spec_per_workflow,
)

REGISTRY = build_default_workflow_registry()
NEW = {(workflow_id, version) for workflow_id, _base, version in COMFY_048_VERSIONS}
ALL = [
    REGISTRY.get_offerable(workflow_id, version)
    for workflow_id in REGISTRY.list_workflow_ids()
    for version in REGISTRY.list_versions(workflow_id)
]
OLD = [spec for spec in ALL if spec.registry_key not in NEW]


def _picks(specs):
    return {spec.workflow_id: spec.workflow_version for spec in latest_spec_per_workflow(specs)}


def test_every_wan_workflow_but_the_single_version_ones_gets_a_new_version() -> None:
    wan = {i for i in REGISTRY.list_workflow_ids() if i.startswith(("wan22_", "wan_animate2_"))}
    assert sorted({i for i, _b, _v in COMFY_048_VERSIONS}) == sorted(
        # The camera engine (UNI3C-MORE-MOVES) was first registered later, so it has no earlier version to copy.
        wan - {"wan22_fun_control_5b_pose_i2v_v1", "wan22_i2v_a14b_camera_v1"}
    )


def test_picker_version_is_the_run_copy_and_unchanged_for_a_workflow_without_one() -> None:
    # COMFY-0482-PICKER: a workflow whose copy ran in VIDEO-02 offers that copy; every other one keeps its version.
    expected = dict(_picks(OLD))
    expected.update(workflow_registry.OWNER_PICKER_VERSIONS)
    assert _picks(ALL) == expected
    assert set(workflow_registry.OWNER_PICKER_VERSIONS) == {
        workflow_id
        for workflow_id, _base, version in COMFY_048_VERSIONS
        if (workflow_id, version) in COMFY_048_VALIDATED and workflow_id in _picks(OLD)
    }


def test_lookup_without_a_version_is_unchanged() -> None:
    for workflow_id in REGISTRY.list_workflow_ids():
        versions = [s.workflow_version for s in OLD if s.workflow_id == workflow_id]
        if len(versions) == 1:
            assert REGISTRY.get_offerable(workflow_id).workflow_version == versions[0]
        else:
            with pytest.raises(WorkflowLookupError):
                REGISTRY.get_offerable(workflow_id)


@pytest.mark.parametrize(("workflow_id", "base", "version"), COMFY_048_VERSIONS)
def test_only_identity_provenance_governance_and_picker_flag_differ(
    workflow_id: str, base: str, version: str
) -> None:
    old = asdict(REGISTRY.get_offerable(workflow_id, base))
    new = asdict(REGISTRY.get_offerable(workflow_id, version))
    ran = (workflow_id, version) in COMFY_048_VALIDATED
    # A copy that ran keeps its base's governance (an approved base has an approved copy); one that did not is experimental.
    approved_by_owner = (workflow_id, version) in COMFY_048_OWNER_APPROVED
    assert new["governance_state"] == (
        "approved" if approved_by_owner else old["governance_state"] if ran else "experimental"
    )
    assert new["pinned_revision"] == f"catalog:{workflow_id}@{version}"
    assert new["backend_defaults"].pop("picker_default") is False
    old["backend_defaults"].pop("picker_default", None)
    provenance = new["backend_defaults"].pop("provenance")
    before = old["backend_defaults"].pop("provenance")
    assert provenance["comfyui_version"] == COMFY_048_VERSION
    assert provenance["comfyui_revision"] == COMFY_048_REVISION
    assert provenance["qualification"].startswith("VALIDATED TO RUN" if ran else "NOT QUALIFIED")
    changed = {"qualification", "comfyui_version", "comfyui_revision"}
    assert {k: v for k, v in provenance.items() if k not in changed} == {
        k: v for k, v in before.items() if k not in changed
    }
    for field in ("workflow_version", "governance_state", "pinned_revision", "governance_notes"):
        old.pop(field)
        new.pop(field)
    assert new == old


COPY_OF = {(workflow_id, base): (workflow_id, v) for workflow_id, base, v in COMFY_048_VERSIONS}


@pytest.mark.parametrize(("base", "copy"), COPY_OF.items())
def test_a_copy_takes_helpers_cache_and_continuation_exactly_when_its_base_does(
    base: tuple[str, str], copy: tuple[str, str]
) -> None:
    assert (copy in HELPER_WORKFLOWS) == (base in HELPER_WORKFLOWS)
    assert is_cache_version(*copy) == is_cache_version(*base)
    for follow_up in (cache_variant, continuation_workflow):
        wanted = follow_up(*base)
        assert follow_up(*copy) == (None if wanted is None else COPY_OF[wanted])


def test_no_cache_or_continuation_pair_mixes_runtimes() -> None:
    for pairs in (CACHE_VARIANTS, CONTINUATION_OF):
        for first, then in pairs.items():
            assert (first in NEW) == (then in NEW)


def test_a_copy_launches_with_the_attention_of_the_version_it_copies() -> None:
    profiles = []
    for workflow_id, base, version in COMFY_048_VERSIONS:
        old = REGISTRY.get_offerable(workflow_id, base)
        new = REGISTRY.get_offerable(workflow_id, version)
        assert launch_attention(new) == launch_attention(old), (workflow_id, version)
        profiles.append(launch_attention(new))
    assert {"ck", "baseline", None} == set(profiles)


def test_a_new_motion_take_moves_with_the_drive_pin_and_a_saved_one_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = ("wan_animate2_drive_continue_i2v_v1", "1.0.0")
    # COMFY-0482-PICKER: the drive pin is its 0.48.2 copy 1.6.0, so a new take continues with that copy's 1.2.0.
    assert workflow_registry.OWNER_PICKER_VERSIONS["wan_animate2_drive_i2v_v1"] == "1.6.0"
    assert new_take_workflow(REGISTRY) == (before[0], "1.2.0")
    saved = MotionTake(driver_path="walk.mp4", driver_sha256="0" * 64).to_dict()

    # With the pin back on 1.4.0 (the 0.38.0 rollback) a new take continues with 1.0.0 again.
    monkeypatch.setitem(
        workflow_registry.OWNER_PICKER_VERSIONS, "wan_animate2_drive_i2v_v1", "1.4.0"
    )
    assert new_take_workflow(REGISTRY) == before
    # A saved take that names no version stays on 1.0.0 either way (no silent rewrite).
    kept = MotionTake.from_dict(saved)
    assert (kept.workflow_id, kept.workflow_version) == before


def test_only_the_versions_that_ran_on_048_are_marked_validated() -> None:
    marked = {
        spec.registry_key
        for spec in ALL
        if str(spec.backend_defaults.get("provenance", {}).get("qualification", "")).startswith(
            "VALIDATED TO RUN"
        )
    }
    assert marked == set(COMFY_048_VALIDATED)
    assert set(COMFY_048_VALIDATED) <= NEW
    assert ("wan22_fun_control_5b_canny_i2v_v1", "1.2.0") not in marked
