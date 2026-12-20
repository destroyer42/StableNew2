"""COMFY-0482-PICKER: the v0.48.2 copy that ran in VIDEO-02 is the picker's version of its workflow."""

from __future__ import annotations

import pytest

from src.app.site_phone_video import make_video_spec
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.whole_driver_clip import _adds_experimental_continuation, plan_for_driver
from src.video.runtime_version_check import runtime_version_warning
from src.video.workflow_catalog_comfy_048 import (
    COMFY_048_OWNER_APPROVED,
    COMFY_048_VALIDATED,
    COMFY_048_VERSION,
    COMFY_048_VERSIONS,
)
from src.video.workflow_picker import recommended_workflow_id
from src.video.workflow_registry import (
    OWNER_PICKER_VERSIONS,
    build_default_workflow_registry,
    latest_spec_per_workflow,
)
from src.video.workflow_warnings import accepted_workflow_warnings, experimental_workflow_warning

REGISTRY = build_default_workflow_registry()
SPECS = [
    REGISTRY.get_offerable(workflow_id, version)
    for workflow_id in REGISTRY.list_workflow_ids()
    for version in REGISTRY.list_versions(workflow_id)
]
PICKS = {spec.workflow_id: spec for spec in latest_spec_per_workflow(SPECS)}
# The copies that ran, for the workflows the picker lists (the continuation workflow is never listed).
RAN = {
    (workflow_id, version)
    for workflow_id, _base, version in COMFY_048_VERSIONS
    if (workflow_id, version) in COMFY_048_VALIDATED and workflow_id in PICKS
}
# The version each of those offered before this package: the one the copy was made from.
BASE_OF_COPY = {(w, v): b for w, b, v in COMFY_048_VERSIONS}


def test_every_workflow_with_a_run_copy_offers_it_and_the_pin_names_no_other() -> None:
    assert {key[0] for key in RAN} == set(OWNER_PICKER_VERSIONS)
    for workflow_id, version in OWNER_PICKER_VERSIONS.items():
        assert (workflow_id, version) in RAN
        assert PICKS[workflow_id].workflow_version == version


def test_the_copy_replaces_the_version_it_was_made_from() -> None:
    # Each pinned copy was made from the version the picker offered before (the 0.38.0 one).
    before = {
        "wan22_ti2v_5b_i2v_v1": "1.6.0",
        "wan22_ti2v_5b_i2v_720p_v1": "1.1.0",
        "wan_animate2_prompt_i2v_v1": "1.3.0",
        "wan_animate2_drive_i2v_v1": "1.4.0",
        "wan22_i2v_a14b_4step_v1": "1.4.0",
        "wan22_i2v_a14b_4step_ck_v1": "1.1.0",
        "wan22_i2v_a14b_4step_full_picture_v1": "1.2.0",
        "wan22_i2v_a14b_4step_full_picture_standard_v1": "1.1.0",
        "wan22_i2v_a14b_flf_v1": "1.2.0",
        "wan22_i2v_a14b_svi": "1.4.0",
    }
    for workflow_id, version in OWNER_PICKER_VERSIONS.items():
        assert BASE_OF_COPY[(workflow_id, version)] == before[workflow_id]


def test_a_workflow_without_a_run_copy_keeps_its_version() -> None:
    assert "wan22_fun_control_5b_canny_i2v_v1" not in OWNER_PICKER_VERSIONS
    assert PICKS["wan22_fun_control_5b_canny_i2v_v1"].workflow_version == "1.1.0"
    assert PICKS["wan22_fun_control_5b_pose_i2v_v1"].workflow_version == "1.0.0"


def test_the_old_versions_stay_registered_and_selectable() -> None:
    for workflow_id, version in OWNER_PICKER_VERSIONS.items():
        base = BASE_OF_COPY[(workflow_id, version)]
        assert base in REGISTRY.list_versions(workflow_id)
        assert REGISTRY.get_offerable(workflow_id, base).workflow_version == base


def test_the_copy_of_an_approved_version_is_approved_and_other_copies_stay_experimental() -> None:
    for workflow_id, version in OWNER_PICKER_VERSIONS.items():
        base = REGISTRY.get_offerable(workflow_id, BASE_OF_COPY[(workflow_id, version)])
        copy = REGISTRY.get_offerable(workflow_id, version)
        if (workflow_id, version) in COMFY_048_OWNER_APPROVED:
            assert copy.governance_state == "approved"
        else:
            assert copy.governance_state == base.governance_state


def test_the_three_reviewed_defaults_raise_no_experimental_warning_and_others_still_do() -> None:
    reviewed = [
        ("wan22_i2v_a14b_4step_full_picture_v1", "1.3.0"),
        ("wan22_ti2v_5b_i2v_v1", "1.7.0"),
        ("wan_animate2_drive_i2v_v1", "1.6.0"),
    ]
    for workflow_id, version in reviewed:
        spec = REGISTRY.get_offerable(workflow_id, version)
        assert not spec.is_experimental
        assert experimental_workflow_warning(spec) is None
        assert accepted_workflow_warnings(spec, opted_in=True) == ()
        # runs with no opt-in at all, so an idle batch is not held as needs OK
        assert REGISTRY.get(workflow_id, version).workflow_version == version
    # every other 0.48.2 copy and a later A14B version (Time-to-Move 1.12.0) still warns
    for workflow_id, version in (
        ("wan_animate2_drive_i2v_v1", "1.7.0"),
        ("wan_animate2_prompt_i2v_v1", "1.4.0"),
        ("wan22_i2v_a14b_4step_v1", "1.12.0"),
    ):
        assert (
            experimental_workflow_warning(REGISTRY.get_offerable(workflow_id, version)) is not None
        )
    assert REGISTRY.get_offerable("wan_animate2_drive_i2v_v1", "1.7.0").is_experimental
    assert REGISTRY.get_offerable("wan_animate2_prompt_i2v_v1", "1.4.0").is_experimental


@pytest.mark.parametrize("workflow_id", sorted(OWNER_PICKER_VERSIONS))
def test_the_default_does_not_warn_on_0482_and_an_explicit_0380_version_does(
    workflow_id: str,
) -> None:
    default = PICKS[workflow_id]
    assert runtime_version_warning(default, COMFY_048_VERSION) is None
    old = REGISTRY.get_offerable(workflow_id, BASE_OF_COPY[(workflow_id, default.workflow_version)])
    warning = runtime_version_warning(old, COMFY_048_VERSION)
    if old.is_experimental:
        assert warning is None  # experimental versions are never warned about (VID-CLIP-372)
    else:
        assert warning is not None and "0.38.0" in warning and old.workflow_version in warning


def test_make_video_and_the_recommendation_stay_approved_and_on_the_run_copy() -> None:
    spec = make_video_spec(_phone_specs())
    assert spec is not None
    assert not spec.is_experimental
    assert (spec.workflow_id, spec.workflow_version) == (
        "wan22_i2v_a14b_4step_full_picture_v1",
        "1.3.0",
    )
    records = [
        {
            "workflow_id": s.workflow_id,
            "governance_state": s.governance_state,
            "experimental": s.is_experimental,
            "make_video_default": s.backend_defaults.get("make_video_default"),
        }
        for s in PICKS.values()
    ]
    assert recommended_workflow_id(records) == "wan22_i2v_a14b_4step_full_picture_v1"


def _phone_specs():
    from src.app.site_phone_video import DefaultWorkflowRegistryPort
    from src.app.site_phone_video import _phone_specs as phone

    return phone(DefaultWorkflowRegistryPort())


def test_a_long_follow_opts_in_only_for_the_continuation_it_adds_itself() -> None:
    registry = DefaultWorkflowRegistryPort()
    chosen = plan_for_driver(registry, 240, engine=("wan_animate2_drive_i2v_v1", "1.6.0"))
    assert registry.get(
        chosen.segments[1].workflow_id, chosen.segments[1].workflow_version
    ).is_experimental
    assert _adds_experimental_continuation(chosen, registry)
    # An experimental first workflow is the user's own choice to opt into, never added for them.
    rollback = plan_for_driver(registry, 240, engine=("wan_animate2_drive_i2v_v1", "1.4.0"))
    assert not _adds_experimental_continuation(rollback, registry)
