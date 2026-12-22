"""ANIM-LONG: the pose-cache version and the two continuation versions of the Animate-2 drive workflow.

No GPU, ComfyUI or network.  The published versions stay byte-identical (pinned below), the new ones are experimental,
opt-in and never the picker's, the continuation graph is the 1.4.0 graph plus exactly the VUX-9d changes, and the
driving-frame consumption rule accepts ``continue_motion`` only in that one shape.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from src.controller.video_workflow_controller import VideoWorkflowController
from src.video.driving_frame_consumption import driving_frame_consumption
from src.video.sequence_admission import takes_identity_image
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_workflow_intent import capability_errors
from src.video.workflow_catalog_wan_animate2 import (
    CACHE_VARIANTS,
    WAN_ANIMATE2_CACHE_NODE,
    WAN_ANIMATE2_CACHE_NODE_ID,
    WAN_ANIMATE2_CACHE_VERSION,
    WAN_ANIMATE2_CARRIED_NODE_ID,
    WAN_ANIMATE2_CONTINUE_CACHE_VERSION,
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
    WAN_ANIMATE2_DRIVE_ID,
    WAN_ANIMATE2_LONG_VERSION,
    animate2_launch_attention,
    cache_variant,
    continuation_workflow,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_launch_attention import launch_attention
from src.video.workflow_registry import (
    OWNER_PICKER_VERSIONS,
    build_default_workflow_registry,
    latest_spec_per_workflow,
)

REGISTRY = build_default_workflow_registry()
PLAIN = (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION)
CACHED = (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_CACHE_VERSION)
CONTINUE = (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)
CONTINUE_CACHED = (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_CACHE_VERSION)
NEW = (CACHED, CONTINUE, CONTINUE_CACHED)

#: sha256 of json.dumps(spec.to_dict(), sort_keys=True, ensure_ascii=False, default=str) and of the prompt template.
#: 1.2.0 to 1.4.0 are captured from the registry before ANIM-LONG touched it: they must not move.  The three new
#: versions are pinned from their first registration.
SPEC_SHA256 = {
    (
        WAN_ANIMATE2_DRIVE_ID,
        "1.2.0",
    ): "6a3875644a770f0ea78ba173fc0d90f41bc32e78f4ca6d73eeb418e5659c6320",
    (
        WAN_ANIMATE2_DRIVE_ID,
        "1.3.0",
    ): "383e31fbe32c6b68dbd7ca7f15ba312cb4dc4db70e3644f3bb5c35b7caec0ded",
    PLAIN: "58413dc084ee7e2c9469f0b5e5a4abc473e4dd0ef46f05e622031a815821b190",
    CACHED: "08a90b87ad018347c0697ff1178e58bbc9fb6f3e337d16104fc8019e1d8c03fa",
    CONTINUE: "83d49bdf9c2d239e0773098981ad738326e006a91b19edbebfd9dca0f4862d31",
    CONTINUE_CACHED: "2a76638eb99c84204fec386edd1369fc9546540e9285a62f985bc20f211a5139",
}
TEMPLATE_SHA256 = {
    PLAIN: "a371227170de97e5a83c154822735a937a3e7ec271bd02ed627c797c442f3065",
    CACHED: "df6a6067b44e4bced57258ff423b188cb1a0bd6d4d14f12aa5540c22f2fd9e22",
    CONTINUE: "08d3fc6c3658922865fcb7d5a4250ee10aeef7ecd28314cb7760fec4eb93dcbb",
    CONTINUE_CACHED: "b0a23839b8f942cbdcea2d93e336c761edbe8eb49aacd7c7d9cd801d4cd3c686",
}


def _spec(key: tuple[str, str]) -> Any:
    return REGISTRY.get(*key, allow_experimental=True)


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()


def _template(key: tuple[str, str]) -> dict[str, Any]:
    return deepcopy(_spec(key).backend_defaults["prompt_template"])


@pytest.mark.parametrize("key", sorted(SPEC_SHA256))
def test_spec_digests_are_pinned(key: tuple[str, str]) -> None:
    assert _digest(_spec(key).to_dict()) == SPEC_SHA256[key]


@pytest.mark.parametrize("key", sorted(TEMPLATE_SHA256))
def test_template_digests_are_pinned(key: tuple[str, str]) -> None:
    assert _digest(_template(key)) == TEMPLATE_SHA256[key]


def test_the_new_versions_are_experimental_opt_in_and_never_the_pickers() -> None:
    for key in NEW:
        spec = _spec(key)
        assert spec.governance_state == "experimental"
        assert spec.backend_defaults["picker_default"] is False
    # COMFY-0482-PICKER: the drive's pin moved from 1.4.0 to its v0.48.2 copy 1.6.0; no listing or task picks a new version.
    assert OWNER_PICKER_VERSIONS[WAN_ANIMATE2_DRIVE_ID] == "1.6.0"
    assert (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION) == PLAIN
    listed = {
        (spec.workflow_id, spec.workflow_version)
        for spec in latest_spec_per_workflow(list(REGISTRY.list_offerable_specs("comfy")))
    }
    assert (WAN_ANIMATE2_DRIVE_ID, "1.6.0") in listed
    assert PLAIN not in listed
    assert not listed & {CACHED, CONTINUE, CONTINUE_CACHED}
    assert WAN_ANIMATE2_CONTINUE_ID not in {workflow for workflow, _version in listed}


def test_the_cache_graph_is_1_4_0_plus_the_cache_node_on_the_model_path() -> None:
    plain, cached = _template(PLAIN), _template(CACHED)

    assert cached.pop(WAN_ANIMATE2_CACHE_NODE_ID) == {
        "class_type": WAN_ANIMATE2_CACHE_NODE,
        "inputs": {"model": ["9", 0], "device": "cpu", "dtype": "default"},
    }
    assert cached["13"]["inputs"]["model"] == [WAN_ANIMATE2_CACHE_NODE_ID, 0]
    cached["13"]["inputs"]["model"] = plain["13"]["inputs"]["model"]
    assert cached == plain
    assert plain["13"]["inputs"]["model"] == ["9", 0]
    # The cache needs the node: its dependency is declared (the probe finds an older runtime without it).
    assert any(
        dependency.locator == WAN_ANIMATE2_CACHE_NODE
        for dependency in _spec(CACHED).dependency_specs
    )
    assert _spec(CACHED).backend_defaults["resource_readiness"]["min_available_ram_gb"] == 32.0
    assert _spec(PLAIN).backend_defaults["resource_readiness"]["min_available_ram_gb"] == 16.0


def test_the_continuation_graph_is_1_4_0_plus_exactly_the_vux9d_changes() -> None:
    plain, continued = _template(PLAIN), _template(CONTINUE)

    # Node 7 loads the original (identity) picture; node 24 loads the carried frame, which is continue_motion.
    assert continued["7"]["inputs"]["image"] == "{{input.identity_image}}"
    assert continued[WAN_ANIMATE2_CARRIED_NODE_ID] == {
        "class_type": "LoadImage",
        "inputs": {"image": "{{input.source_image}}"},
    }
    consumer = continued["10"]["inputs"]
    assert consumer["continue_motion"] == [WAN_ANIMATE2_CARRIED_NODE_ID, 0]
    assert consumer["reference_image"] == ["7", 0]
    assert consumer["video_frame_offset"] == 0 and type(consumer["video_frame_offset"]) is int
    # Undo the three changes and nothing else differs.
    continued["7"]["inputs"]["image"] = plain["7"]["inputs"]["image"]
    del continued[WAN_ANIMATE2_CARRIED_NODE_ID], continued["10"]["inputs"]["continue_motion"]
    assert continued == plain


def test_the_cached_continuation_is_the_continuation_plus_the_cache() -> None:
    plain, both = _template(CONTINUE), _template(CONTINUE_CACHED)
    del both[WAN_ANIMATE2_CACHE_NODE_ID]
    both["13"]["inputs"]["model"] = plain["13"]["inputs"]["model"]
    assert both == plain


def test_the_continuation_binds_the_carried_frame_and_the_original_picture() -> None:
    bindings = {binding.binding_name: binding for binding in _spec(CONTINUE).input_bindings}

    assert bindings["source_image"].source_field == "input_image_path"
    assert (
        bindings["identity_image"].source_field
        == "stage_config.source_preparation.prepared_image_path"
    )
    assert bindings["identity_image"].required
    assert takes_identity_image(_spec(CONTINUE)) and not takes_identity_image(_spec(PLAIN))
    assert "identity_image" not in _spec(PLAIN).declared_input_names
    assert any(
        dependency.dependency_kind == "node_input" and dependency.locator == "continue_motion"
        for dependency in _spec(CONTINUE).dependency_specs
    )


def test_compiled_inputs_are_the_carried_frame_and_the_original(tmp_path: Path) -> None:
    carried, original = tmp_path / "carried.png", tmp_path / "original.png"
    clip = tmp_path / "driver.mp4"
    for path in (carried, original, clip):
        path.write_bytes(b"x")
    request = VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config={
            "seed": 1,
            "frame_count": 121,
            "pose_video_path": str(clip),
            "source_preparation": {
                "target_dimensions": {"width": 480, "height": 832},
                "prepared_image_path": str(original),
            },
            "operator_controls": {
                "pose_prompt": "walking",
                "pose_strength": 1.0,
                "pose_start_percent": 0.0,
                "pose_end_percent": 0.85,
                "reference_image_strength": 1.3,
            },
        },
        output_dir=tmp_path / "run",
        input_image_path=carried,
        prompt="a woman",
        job_id="job-x",
        workflow_id=CONTINUE[0],
        workflow_version=CONTINUE[1],
        experimental_opt_in=True,
    )

    compiled = WorkflowCompiler().compile(_spec(CONTINUE), request)
    graph = compiled.backend_payload["prompt"]

    assert graph["7"]["inputs"]["image"] == str(original)
    assert graph[WAN_ANIMATE2_CARRIED_NODE_ID]["inputs"]["image"] == str(carried)
    assert graph["10"]["inputs"]["video_frame_offset"] == 0
    assert graph["10"]["inputs"]["reference_image_strength"] == 1.3
    assert graph["10"]["inputs"]["pose_end_percent"] == 0.85


def test_launch_attention_is_ck_for_every_segment_of_a_whole_driver_clip() -> None:
    for key in (PLAIN, CACHED, CONTINUE, CONTINUE_CACHED):
        assert animate2_launch_attention(_spec(key)) == "ck"
        assert launch_attention(_spec(key)) == "ck"
    assert animate2_launch_attention(_spec((WAN_ANIMATE2_DRIVE_ID, "1.2.0"))) is None


def test_every_segment_of_a_whole_driver_clip_loads_the_same_models() -> None:
    def models(key: tuple[str, str]) -> set[str]:
        return {d.locator for d in _spec(key).dependency_specs if d.dependency_kind == "model_file"}

    assert models(PLAIN) == models(CACHED) == models(CONTINUE) == models(CONTINUE_CACHED)


def test_the_variant_maps_name_the_cache_and_the_continuation() -> None:
    assert cache_variant(*PLAIN) == CACHED and cache_variant(*CACHED) is None
    assert continuation_workflow(*PLAIN) == CONTINUE
    assert continuation_workflow(*CACHED) == CONTINUE_CACHED
    assert continuation_workflow(WAN_ANIMATE2_DRIVE_ID, "1.3.0") is None
    # VIDEO-01-HELPERS: and the ComfyUI v0.48.2 copy of each, paired among themselves (1.8.0: ANIMATE2-FRAMES-OUT).
    assert set(CACHE_VARIANTS) == {
        PLAIN,
        (WAN_ANIMATE2_DRIVE_ID, "1.6.0"),
        (WAN_ANIMATE2_DRIVE_ID, "1.8.0"),
    }


def test_a_continuation_segment_is_refused_as_a_clip_of_its_own() -> None:
    spec = _spec(CONTINUE)
    form = {"experimental_opt_in": True, "prompt": "x", "pose_video_path": "d.mp4"}

    assert any("later segment" in text for text in capability_errors(spec, form))
    assert not any(
        "later segment" in text for text in capability_errors(spec, form, prompt_per_segment=True)
    )
    assert not any("later segment" in text for text in capability_errors(_spec(PLAIN), form))


def test_the_follow_picker_never_selects_a_whole_driver_version(tmp_path: Path) -> None:
    controller = VideoWorkflowController(app_controller=None)
    records = controller.list_workflow_specs()
    versions = {(r["workflow_id"], r["workflow_version"]) for r in records}

    # COMFY-0482-PICKER: the picker offers the drive's 0.48.2 copy of 1.4.0 (1.6.0), never a whole-driver version.
    assert (WAN_ANIMATE2_DRIVE_ID, "1.6.0") in versions
    assert not versions & {CACHED, CONTINUE, CONTINUE_CACHED}


# --- the driving-frame consumption rule ---------------------------------------------------------


def _consumption(key: tuple[str, str], mutate: Any = None, *, revision: str | None = None) -> Any:
    spec = _spec(key)
    template = _template(key)
    if mutate is not None:
        mutate(template)
    defaults = deepcopy(dict(spec.backend_defaults))
    defaults["prompt_template"] = template
    if revision is not None:
        defaults["provenance"]["comfyui_revision"] = revision
    return driving_frame_consumption(replace(spec, backend_defaults=defaults))


def test_the_continuation_shape_is_verified_and_says_what_it_reads() -> None:
    for key in (PLAIN, CACHED, CONTINUE, CONTINUE_CACHED):
        assert _consumption(key).verified
    assert "carried frame" in _consumption(CONTINUE).rule
    assert "carried frame" not in _consumption(PLAIN).rule


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t["10"]["inputs"].__setitem__("video_frame_offset", 1),
        lambda t: t["10"]["inputs"].__setitem__("video_frame_offset", ["24", 0]),
        lambda t: t[WAN_ANIMATE2_CARRIED_NODE_ID]["inputs"].__setitem__("image", "/x/other.png"),
        lambda t: t[WAN_ANIMATE2_CARRIED_NODE_ID]["inputs"].__setitem__(
            "image", "{{input.identity_image}}"
        ),
        lambda t: t["7"]["inputs"].__setitem__("image", "{{input.source_image}}"),
        lambda t: t["10"]["inputs"].__setitem__("continue_motion", ["7", 0]),
        lambda t: t["10"]["inputs"].__setitem__("continue_motion", ["99", 0]),
        lambda t: t["10"]["inputs"].__setitem__("reference_image", ["24", 0]),
        lambda t: t["10"]["inputs"].__delitem__("reference_image"),
    ],
)
def test_continue_motion_is_refused_outside_the_one_read_shape(mutate: Any) -> None:
    verdict = _consumption(CONTINUE, mutate)

    assert not verdict.verified and "seeks into the driving video" in verdict.reason


def test_continue_motion_on_a_plain_drive_graph_stays_refused() -> None:
    """The earlier 212 mutation: a drive graph that adds continue_motion and a seek is not the verified shape."""

    def seek(template: dict[str, Any]) -> None:
        template["24"] = {"class_type": "LoadImage", "inputs": {"image": "{{input.source_image}}"}}
        template["10"]["inputs"]["continue_motion"] = ["24", 0]
        template["10"]["inputs"]["video_frame_offset"] = 8

    assert not _consumption(PLAIN, seek).verified
    assert not _consumption(
        PLAIN, lambda t: t["10"]["inputs"].__setitem__("continue_motion", ["7", 0])
    ).verified


def test_the_continuation_rule_is_tied_to_the_revision_that_was_read() -> None:
    assert not _consumption(CONTINUE, revision="73c9bad4d21e7addbe1d13bc92eee0f1431b017d").verified
    assert not _consumption(CONTINUE, revision="").verified
