"""WAN-LORA: up to two pinned helper LoRAs on the A14B 4-step graphs, and nothing else changed."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.assets import wan_helper_lora_pins as pins
from src.assets.resource_catalog import load_catalog
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.njr_core_v26 import thaw_json
from src.video import wan_helper_loras as helpers
from src.video.motion_rerun import (
    intent_snapshot,
    rerun_edits,
    rerun_form_state,
    rerun_submission_form,
)
from src.video.video_workflow_intent import EXPERIMENTAL_OPT_IN_FIELD
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_HIGH_LORA,
    WAN_A14B_ID,
    WAN_A14B_LOW_LORA,
    WAN_A14B_MERGED_VERSION,
    WAN_A14B_VERSION,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_registry import build_default_workflow_registry
from tests.video.test_vid_clip_370_candidate_specs import (
    _a14b_backend,
    _a14b_info,
    _a14b_request,
    _FramesFake,
)
from tests.video.test_vid_frame_sizes import _png
from tests.video.test_vid_warm_373_a14b_reuse import _no_encode as _no_encode
from tests.video.test_vid_warm_373_a14b_reuse import _stats

REGISTRY = build_default_workflow_registry()
DR = "dr34ml4y-i2v-v2"
GENERAL = "general-nsfw-v008a"
K3NK = "k3nk-4llinone-v1"


def _spec(workflow_id: str = WAN_A14B_ID, version: str = WAN_A14B_VERSION) -> Any:
    return REGISTRY.get(workflow_id, version, allow_experimental=True)


def _slot(helper: str, high: Any = 0.6, low: Any = 0.6) -> dict[str, Any]:
    return {"helper": helper, "high": high, "low": low}


def _graph(spec: Any, request: Any) -> dict[str, Any]:
    return WorkflowCompiler().compile(spec, request).backend_payload["prompt"]


def _chain(graph: dict[str, Any], node_id: str) -> list[tuple[str, float]]:
    """The LoRAs feeding ``node_id``'s model input, from the expert outwards."""

    chain: list[tuple[str, float]] = []
    source = graph[node_id]["inputs"]["model"][0]
    while graph[source]["class_type"] == "LoraLoaderModelOnly":
        inputs = graph[source]["inputs"]
        chain.append((inputs["lora_name"], inputs["strength_model"]))
        source = inputs["model"][0]
    return chain[::-1]


def test_the_catalog_pins_exactly_the_files_the_workflow_admits() -> None:
    catalog = load_catalog()
    entries = [r for r in catalog.resources if r.capability.id == "video.wan_helper_lora"]
    cataloged = {
        (v.suggested_filename, v.size_bytes, v.sha256)
        for resource in entries
        for spec in resource.files
        for v in spec.variants
    }
    pinned = {
        (item.name, item.size_bytes, item.sha256)
        for helper in pins.WAN_HELPER_LORAS
        for item in (helper.high, helper.low)
        if item is not None
    }
    assert cataloged == pinned and len(pinned) == 6
    assert all(len(item[2]) == 64 for item in pinned)
    assert not {WAN_A14B_HIGH_LORA, WAN_A14B_LOW_LORA} & {item[0] for item in pinned}


@pytest.mark.parametrize("identity", sorted(helpers.HELPER_WORKFLOWS))
def test_every_helper_workflow_chains_after_the_fixed_speed_lora(identity, tmp_path) -> None:
    spec = _spec(*identity)
    request = _a14b_request(tmp_path, workflow_id=identity[0], version=identity[1])
    request.end_anchor_path = request.input_image_path
    plain = _graph(spec, request)
    request.stage_config[helpers.HELPER_LORAS_KEY] = helpers.resolve_helper_loras(
        spec, [_slot(GENERAL, 0.9, 0.5), _slot(DR, 0.3, 0)]
    )

    graph = _graph(spec, request)

    assert _chain(graph, "5") == [
        (WAN_A14B_HIGH_LORA, 1.0),
        ("NSFW-22-H-e8.safetensors", 0.9),
        ("DR34ML4Y_I2V_14B_HIGH_V2.safetensors", 0.3),
    ]
    assert _chain(graph, "6") == [
        (WAN_A14B_LOW_LORA, 1.0),
        ("NSFW-22-L-e8.safetensors", 0.5),
    ]
    # Apart from the added loaders and the two rewired inputs, the graph is the one the job had without helpers.
    added = set(graph) - set(plain)
    assert added == {"101", "102", "201"}
    assert {node: graph[node] for node in plain if node not in ("5", "6")} == {
        node: plain[node] for node in plain if node not in ("5", "6")
    }


def test_a_job_without_helpers_compiles_the_unchanged_graph(tmp_path) -> None:
    request = _a14b_request(tmp_path)
    plain = _graph(_spec(), request)
    for empty in (None, []):
        request.stage_config[helpers.HELPER_LORAS_KEY] = empty
        assert _graph(_spec(), request) == plain
    assert {node["class_type"] for node in plain.values()} >= {"LoraLoaderModelOnly"}
    assert set(plain) == {str(n) for n in range(1, 17)}


@pytest.mark.parametrize(
    ("slots", "reason"),
    [
        ([_slot("someone-elses-lora")], "not a pinned helper"),
        ([_slot(DR), _slot(DR)], "chosen twice"),
        ([_slot(DR), _slot(GENERAL), _slot(K3NK)], "At most 2"),
        ([_slot(DR, 0.1, 0.5)], "between 0.2 and 1"),
        ([_slot(DR, 0.5, 1.1)], "between 0.2 and 1"),
        ([_slot(DR, -0.5, 0.5)], "between 0.2 and 1"),
        ([_slot(DR, "nan", 0.5)], "between 0.2 and 1"),
        ([_slot(DR, "strong", 0.5)], "must be a number"),
        ([_slot(DR, 0, 0)], "both strengths at 0"),
        ([_slot(DR, 1.0, 0.5), _slot(GENERAL, 0.6, 0.5)], "high-noise strengths add to 1.6"),
        ([_slot(DR, 0.5, 0.9), _slot(GENERAL, 0.5, 0.7)], "low-noise strengths add to 1.6"),
        ([{"helper": DR, "high": 0.5, "low": 0.5, "path": "x"}], "Unknown helper LoRA setting"),
        ("dr", "list of slots"),
    ],
)
def test_choices_outside_the_policy_are_refused_with_the_reason(slots, reason) -> None:
    with pytest.raises(ValueError, match=reason):
        helpers.resolve_helper_loras(_spec(), slots)


def test_other_workflows_take_no_helpers() -> None:
    merged = _spec(WAN_A14B_ID, WAN_A14B_MERGED_VERSION)
    assert helpers.helper_lora_projection(merged) is None
    with pytest.raises(ValueError, match="does not take helper LoRAs"):
        helpers.resolve_helper_loras(merged, [_slot(DR)])


def test_the_combined_limit_itself_is_allowed_and_blank_means_the_default() -> None:
    frozen = helpers.resolve_helper_loras(_spec(), [_slot(GENERAL, "", ""), _slot(DR, 0.6, 0.6)])
    assert [(slot["high"], slot["low"]) for slot in frozen] == [(0.9, 0.9), (0.6, 0.6)]


def test_a_one_half_helper_refuses_a_strength_for_the_missing_half(monkeypatch) -> None:
    only_low = pins.WanHelperLora(
        "low-only", "Low only", "1", 0.5, None, pins.WAN_HELPER_LORAS[0].low
    )
    monkeypatch.setattr(helpers, "WAN_HELPER_LORAS", (only_low,))
    with pytest.raises(ValueError, match="no high-noise file"):
        helpers.resolve_helper_loras(_spec(), [_slot("low-only", 0.5, 0.5)])
    frozen = helpers.resolve_helper_loras(_spec(), [{"helper": "low-only"}])
    assert (frozen[0]["high"], frozen[0]["low"], set(frozen[0]["files"])) == (0.0, 0.5, {"low"})


def test_a_frozen_record_that_no_longer_matches_the_pins_is_refused(tmp_path) -> None:
    frozen = helpers.resolve_helper_loras(_spec(), [_slot(DR)])
    frozen[0]["files"]["high"]["sha256"] = "0" * 64
    request = _a14b_request(tmp_path)
    request.stage_config[helpers.HELPER_LORAS_KEY] = frozen
    with pytest.raises(ValueError, match="does not match the pinned files"):
        _graph(_spec(), request)


# --- the served files, through the real backend over a fake ComfyUI ---------------------------------------------


def _tiny(name: str, content: bytes) -> pins.WanHelperFile:
    return pins.WanHelperFile(name, len(content), hashlib.sha256(content).hexdigest(), "1")


@pytest.fixture
def tiny(monkeypatch):
    files = {"high": b"high-bytes", "low": b"low-bytes!"}
    helper = pins.WanHelperLora(
        "tiny",
        "Tiny",
        "1",
        0.5,
        _tiny("tiny_high.safetensors", files["high"]),
        _tiny("tiny_low.safetensors", files["low"]),
    )
    monkeypatch.setattr(helpers, "WAN_HELPER_LORAS", (helper,))
    return files


def _backend(tmp_path: Path, offered: list[str]) -> tuple[Any, Any, Path]:
    info = _a14b_info()
    info["LoraLoaderModelOnly"]["input"]["required"]["lora_name"][0].extend(offered)
    client = _FramesFake(tmp_path, save_node="16", info=info, stats=_stats(free_mib=11800.0))
    backend = _a14b_backend(client, tmp_path)
    source = tmp_path / "comfy_source"
    backend.fake_manager.config.working_dir = str(source)
    loras = source / "models" / "loras"
    loras.mkdir(parents=True)
    return backend, client, loras


def _helper_request(tmp_path: Path) -> Any:
    request = _a14b_request(tmp_path)
    request.stage_config[helpers.HELPER_LORAS_KEY] = helpers.resolve_helper_loras(
        _spec(), [{"helper": "tiny"}]
    )
    request.output_dir = tmp_path / "run"
    return request


NAMES = ["tiny_high.safetensors", "tiny_low.safetensors"]


@pytest.mark.usefixtures("_no_encode")
def test_a_verified_helper_job_runs_and_records_the_files_it_used(tmp_path, tiny) -> None:
    backend, client, loras = _backend(tmp_path, NAMES)
    (loras / NAMES[0]).write_bytes(tiny["high"])
    (loras / NAMES[1]).write_bytes(tiny["low"])

    result = backend.execute(None, _helper_request(tmp_path))

    (queued,) = client.queued
    graph = queued["prompt"]
    assert _chain(graph, "5")[1:] == [("tiny_high.safetensors", 0.5)]
    assert _chain(graph, "6")[1:] == [("tiny_low.safetensors", 0.5)]
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    recorded = manifest[helpers.HELPER_LORAS_KEY]
    assert recorded[0]["helper"] == "tiny"
    assert recorded[0]["files"]["high"]["sha256"] == hashlib.sha256(tiny["high"]).hexdigest()


@pytest.mark.parametrize(
    ("high", "reason"),
    [
        (None, "missing"),
        (b"other-length", "size differs"),
        (b"HIGH-bytes", "SHA-256 differs"),
    ],
)
def test_a_served_file_that_is_not_the_pinned_one_stops_the_job_before_dispatch(
    tmp_path, tiny, high, reason
) -> None:
    backend, client, loras = _backend(tmp_path, NAMES)
    if high is not None:
        (loras / NAMES[0]).write_bytes(high)
    (loras / NAMES[1]).write_bytes(tiny["low"])

    with pytest.raises(ValueError, match=reason):
        backend.execute(None, _helper_request(tmp_path))

    assert not client.queued


def test_a_same_named_file_in_a_second_lora_folder_must_match_too(tmp_path, tiny) -> None:
    frozen = helpers.resolve_helper_loras(_spec(), [{"helper": "tiny"}])
    first, second = tmp_path / "a", tmp_path / "b"
    for folder in (first, second):
        folder.mkdir()
        (folder / NAMES[0]).write_bytes(tiny["high"])
        (folder / NAMES[1]).write_bytes(tiny["low"])
    assert helpers.helper_file_issues(frozen, [first, second]) == ()
    (second / NAMES[1]).write_bytes(b"low-bytes?")
    (issue,) = helpers.helper_file_issues(frozen, [first, second])
    assert "SHA-256 differs" in issue and str(second) in issue


def test_a_comfyui_that_does_not_list_the_helper_file_is_refused(tmp_path, tiny) -> None:
    backend, client, loras = _backend(tmp_path, NAMES[:1])
    (loras / NAMES[0]).write_bytes(tiny["high"])
    (loras / NAMES[1]).write_bytes(tiny["low"])

    with pytest.raises(RuntimeError, match="does not offer the helper LoRA file"):
        backend.execute(None, _helper_request(tmp_path))

    assert not client.queued


# --- the frozen job and "Again with changes" --------------------------------------------------------------------


def _build(tmp_path: Path, form_changes: dict[str, Any], **build_kwargs: Any) -> Any:
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(tmp_path / "out"),
    )
    source = tmp_path / "source.png"
    if not source.exists():
        _png(source, (720, 1280))
    form = {
        "workflow_id": WAN_A14B_ID,
        "workflow_version": WAN_A14B_VERSION,
        "prompt": "the person waves",
        "seed": "7",
        EXPERIMENTAL_OPT_IN_FIELD: False,
        **form_changes,
    }
    frozen = builder.freeze_inputs(source, form, prompt_per_segment=False)
    return builder.build_job(form, frozen, **build_kwargs).njr


def _stage(njr: Any) -> dict[str, Any]:
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


def test_the_choice_travels_in_the_job_and_a_job_without_one_has_no_trace(tmp_path) -> None:
    plain = _build(tmp_path, {})
    assert helpers.HELPER_LORAS_KEY not in _stage(plain)
    assert helpers.HELPER_LORAS_KEY not in thaw_json(plain.extra_metadata)["video_workflow"]

    chosen = _build(tmp_path, {helpers.HELPER_LORAS_KEY: [_slot(DR, "0.5", "0")]})
    (recorded,) = _stage(chosen)[helpers.HELPER_LORAS_KEY]
    assert (recorded["helper"], recorded["high"], recorded["low"]) == (DR, 0.5, 0.0)
    assert set(recorded["files"]) == {"high"}
    metadata = thaw_json(chosen.extra_metadata)["video_workflow"]
    assert metadata[helpers.HELPER_LORAS_KEY] == [recorded]
    assert set(_stage(chosen)) - set(_stage(plain)) == {helpers.HELPER_LORAS_KEY}


def test_a_refused_choice_queues_nothing_and_a_plan_without_the_block_is_refused(tmp_path) -> None:
    with pytest.raises(ValueError, match="At most 2"):
        _build(tmp_path, {helpers.HELPER_LORAS_KEY: [_slot(DR), _slot(GENERAL), _slot(K3NK)]})
    with pytest.raises(ValueError, match="frozen into every segment"):
        _build(
            tmp_path,
            {helpers.HELPER_LORAS_KEY: [_slot(DR)]},
            sequence_plan={"sequence_id": "s", "segments": []},
        )


def test_again_with_changes_keeps_the_helpers_and_names_an_edit(tmp_path) -> None:
    parent = _build(tmp_path, {helpers.HELPER_LORAS_KEY: [_slot(DR, 0.5, 0.4)]})
    snapshot = intent_snapshot(parent)
    form = rerun_form_state(snapshot)
    assert form[helpers.HELPER_LORAS_KEY] == [_slot(DR, 0.5, 0.4)]
    assert rerun_edits(snapshot, form) == ()
    typed = {**form, helpers.HELPER_LORAS_KEY: [_slot(DR, "0.5", "0.4")]}
    assert rerun_edits(snapshot, typed) == ()
    changed = {**form, helpers.HELPER_LORAS_KEY: [_slot(DR, 0.5, 0.8)]}
    assert rerun_edits(snapshot, changed) == (helpers.HELPER_LORAS_KEY,)
    removed = {key: value for key, value in form.items() if key != helpers.HELPER_LORAS_KEY}
    assert rerun_edits(snapshot, removed) == (helpers.HELPER_LORAS_KEY,)

    again = rerun_submission_form(snapshot, snapshot, None)
    rebuilt = _build(tmp_path, {helpers.HELPER_LORAS_KEY: again[helpers.HELPER_LORAS_KEY]})
    assert _stage(rebuilt)[helpers.HELPER_LORAS_KEY] == _stage(parent)[helpers.HELPER_LORAS_KEY]
    assert helpers.HELPER_LORAS_KEY not in rerun_form_state(intent_snapshot(_build(tmp_path, {})))


def test_the_projection_lists_only_the_pinned_helpers() -> None:
    projection = helpers.helper_lora_projection(_spec())
    assert [item["id"] for item in projection["helpers"]] == [GENERAL, DR, K3NK]
    assert projection["slots"] == 2 and SimpleNamespace(**projection).combined_maximum == 1.5
