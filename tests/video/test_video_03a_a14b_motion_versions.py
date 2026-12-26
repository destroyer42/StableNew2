"""VIDEO-03A: the experimental A14B motion versions 1.6.0, 1.7.0 and 1.8.0.

Deterministic and GPU-free: catalog, compiled graph, controls and a fake Comfy client. It demonstrates no
motion, speed or quality.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_HIGH_LORA,
    WAN_A14B_ID,
    WAN_A14B_LOW_LORA,
    WAN_A14B_STOCK_NODES,
    a14b_launch_attention,
)
from src.video.workflow_catalog_wan_a14b_motion import (
    WAN_A14B_260412_HIGH_LORA,
    WAN_A14B_260412_LORA_REVISION,
    WAN_A14B_260412_LOW_LORA,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_controls import operator_controls, resolve_operator_controls
from src.video.workflow_registry import build_default_workflow_registry, latest_spec_per_workflow
from tests.video.test_vid_clip_370_candidate_specs import (
    _a14b_backend,
    _a14b_request,
    _fake_export,
    _FramesFake,
)

THREE_PASS = ("1.6.0", "1.8.0")
NEW = ("1.6.0", "1.7.0", "1.8.0")
LORAS = {
    "1.6.0": (WAN_A14B_HIGH_LORA, WAN_A14B_LOW_LORA),
    "1.7.0": (WAN_A14B_260412_HIGH_LORA, WAN_A14B_260412_LOW_LORA),
    "1.8.0": (WAN_A14B_260412_HIGH_LORA, WAN_A14B_260412_LOW_LORA),
}


def _spec(version: str):
    return build_default_workflow_registry().get(WAN_A14B_ID, version, allow_experimental=True)


def _request(tmp: Path, version: str, controls: dict[str, Any] | None = None):
    request = _a14b_request(tmp, version=version)
    resolved = resolve_operator_controls(_spec(version), {"operator_controls": controls or {}})
    if resolved is not None:
        request.stage_config["operator_controls"] = resolved
    return request


def _compiled(version: str, tmp: Path, controls: dict[str, Any] | None = None) -> dict[str, Any]:
    compiled = WorkflowCompiler().compile(_spec(version), _request(tmp, version, controls))
    return compiled.backend_payload["prompt"]


def _passes(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """The samplers in execution order, each with the expert file, LoRA and CFG it runs."""

    samplers = {k: n for k, n in graph.items() if n["class_type"] == "KSamplerAdvanced"}
    order = []
    key = graph["15"]["inputs"]["samples"][0]
    while key in samplers:
        order.append(samplers[key]["inputs"])
        key = samplers[key]["inputs"]["latent_image"][0]
    passes = []
    for inputs in reversed(order):
        model = graph[inputs["model"][0]]["inputs"]["model"][0]
        lora = graph[model]["inputs"].get("lora_name")
        if lora:
            model = graph[model]["inputs"]["model"][0]
        passes.append(
            {
                "expert": graph[model]["inputs"]["unet_name"].split("_i2v_")[1].split("_")[0],
                "lora": lora,
                "cfg": inputs["cfg"],
                "steps": inputs["steps"],
                "range": (inputs["start_at_step"], inputs["end_at_step"]),
                "noise": inputs["add_noise"],
                "leftover": inputs["return_with_leftover_noise"],
            }
        )
    return passes


def test_the_versions_are_experimental_opt_in_and_change_no_default() -> None:
    registry = build_default_workflow_registry()

    # 1.5.0 is VIDEO-01 part B; VIDEO-03A skipped the number for it.
    assert registry.list_versions(WAN_A14B_ID) == [
        "1.0.0",
        "1.1.0",
        "1.10.0",  # VIDEO-06A
        "1.11.0",  # VIDEO-06A
        "1.12.0",  # VIDEO-10A
        "1.13.0",  # VIDEO-LIMITS-A14B-OLD
        "1.14.0",  # VIDEO-LIMITS-A14B-OLD
        "1.15.0",  # VIDEO-05A
        "1.16.0",  # WAN-THREE-PASS-CLEAN
        "1.2.0",
        "1.3.0",
        "1.4.0",
        "1.5.0",
        *NEW,
        "1.9.0",  # VIDEO-LIMITS-WARN
    ]
    for version in NEW:
        spec = _spec(version)
        assert spec.is_experimental and "(Experimental)" in spec.display_name
        assert "estimate" in spec.display_name
        assert spec.backend_defaults["make_video_default"] is False
        assert a14b_launch_attention(spec) == "baseline"
        with pytest.raises(KeyError, match="explicit experimental opt-in"):
            registry.get(WAN_A14B_ID, version)
        stock = {d.locator for d in spec.dependency_specs if d.dependency_kind == "stock_node"}
        assert stock == set(WAN_A14B_STOCK_NODES)
    offered = [s for s in registry.list_offerable_specs("comfy") if s.workflow_id == WAN_A14B_ID]
    # COMFY-0482-PICKER: the entry is the approved 0.48.2 copy 1.5.0 of 1.4.0, never a motion version.
    assert [s.workflow_version for s in latest_spec_per_workflow(offered)] == ["1.5.0"]


@pytest.mark.parametrize("version", THREE_PASS)
def test_three_passes_run_2_2_2_with_the_lora_only_after_the_first(
    tmp_path: Path, version: str
) -> None:
    high, low = LORAS[version]
    passes = _passes(_compiled(version, tmp_path))

    assert [p["expert"] for p in passes] == ["high", "high", "low"]
    assert [p["lora"] for p in passes] == [None, high, low]
    assert [p["cfg"] for p in passes] == [3.0, 1.0, 1.0]
    assert [p["range"] for p in passes] == [(0, 2), (2, 4), (4, 6)]
    assert [p["steps"] for p in passes] == [6, 6, 6]
    assert [p["noise"] for p in passes] == ["enable", "disable", "disable"]
    assert [p["leftover"] for p in passes] == ["enable", "enable", "disable"]


def test_the_1_7_0_graph_is_1_0_0s_with_only_the_lora_names_changed(tmp_path: Path) -> None:
    base, arm = _compiled("1.0.0", tmp_path), _compiled("1.7.0", tmp_path)

    base["3"]["inputs"]["lora_name"] = WAN_A14B_260412_HIGH_LORA
    base["4"]["inputs"]["lora_name"] = WAN_A14B_260412_LOW_LORA
    assert arm == base
    assert [p["range"] for p in _passes(arm)] == [(0, 2), (2, 4)]


@pytest.mark.parametrize("version", ("1.7.0", "1.8.0"))
def test_the_260412_loras_are_pinned_by_sha256_and_revision(version: str) -> None:
    spec = _spec(version)
    described = {d.locator: d.description for d in spec.dependency_specs}
    provenance = spec.backend_defaults["provenance"]

    for name, digest in (
        (
            WAN_A14B_260412_HIGH_LORA,
            "5a2a353bc16a8fe02558ee8213ba50f8f800c2bae3d0f6ba0f00c59988397075",
        ),
        (
            WAN_A14B_260412_LOW_LORA,
            "ae83c2c0ae7eef3daaef446ff5ad2bd8e78f64576cc2577c577a7e749c5ce5ce",
        ),
    ):
        assert provenance["files"][name] == digest
        assert digest[:16] in described[name]
        assert WAN_A14B_260412_LORA_REVISION[:12] in described[name]
    assert WAN_A14B_HIGH_LORA not in described and WAN_A14B_HIGH_LORA not in provenance["files"]


def test_the_other_versions_declare_no_controls() -> None:
    assert operator_controls(_spec("1.0.0")) == []
    assert operator_controls(_spec("1.7.0")) == []


@pytest.mark.parametrize("version", THREE_PASS)
def test_control_limits_and_whole_step_values(version: str) -> None:
    limits = {
        c["name"]: (c["minimum"], c["default"], c["maximum"])
        for c in operator_controls(_spec(version))
    }
    assert limits == {
        "first_pass_end": (1, 2, 2),
        "high_noise_end": (3, 4, 5),
        "total_steps": (6, 6, 10),
        "first_pass_cfg": (2, 3, 5),
    }
    # No combination of the limits can give an empty pass.
    assert limits["first_pass_end"][2] < limits["high_noise_end"][0]
    assert limits["high_noise_end"][2] < limits["total_steps"][0]

    spec = _spec(version)
    resolved = resolve_operator_controls(
        spec, {"operator_controls": {"total_steps": "8.0", "first_pass_cfg": "3.5"}}
    )
    assert resolved == {
        "first_pass_end": 2,
        "high_noise_end": 4,
        "total_steps": 8,
        "first_pass_cfg": 3.5,
    }
    assert [type(resolved[n]) for n in ("first_pass_end", "high_noise_end", "total_steps")] == [
        int
    ] * 3
    for name, value in (
        ("total_steps", "6.5"),
        ("first_pass_end", "1.5"),
        ("high_noise_end", "3.5"),
    ):
        with pytest.raises(ValueError, match="whole number"):
            resolve_operator_controls(spec, {"operator_controls": {name: value}})
    for name, value in (("first_pass_end", "0"), ("high_noise_end", "6"), ("total_steps", "11")):
        with pytest.raises(ValueError, match="must be between"):
            resolve_operator_controls(spec, {"operator_controls": {name: value}})


def test_changed_controls_reach_every_pass(tmp_path: Path) -> None:
    passes = _passes(
        _compiled(
            "1.6.0",
            tmp_path,
            {
                "first_pass_end": "1",
                "high_noise_end": "3",
                "total_steps": "8",
                "first_pass_cfg": "4",
            },
        )
    )

    assert [p["range"] for p in passes] == [(0, 1), (1, 3), (3, 8)]
    assert [p["steps"] for p in passes] == [8, 8, 8]
    assert [p["cfg"] for p in passes] == [4.0, 1.0, 1.0]


@pytest.mark.parametrize("version", NEW)
def test_an_opted_in_job_completes_on_the_fake_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setattr("src.video.frames_out.export_image_sequence_video", _fake_export)
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.write_video_container_metadata", lambda *_a, **_k: True
    )
    spec = _spec(version)
    info: dict[str, Any] = {
        d.locator: {"input": {"required": {}}}
        for d in spec.dependency_specs
        if d.dependency_kind == "stock_node"
    }
    for dependency in spec.dependency_specs:
        if dependency.dependency_kind == "model_file":
            loader, _, input_name = dependency.version_hint.partition(".")
            listed = info[loader]["input"]["required"].setdefault(input_name, [[]])
            listed[0].append(dependency.locator)
    client = _FramesFake(tmp_path, save_node="16", info=info)

    result = _a14b_backend(client, tmp_path).execute(None, _request(tmp_path, version))

    assert result is not None
    assert len(client.queued) == 1


def test_the_clean_three_pass_version_only_makes_the_first_pass_finer(tmp_path: Path) -> None:
    """WAN-THREE-PASS-CLEAN: 6 steps of 18 without the LoRA, then the same LoRA steps as 1.9.0."""

    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
    old, new = _compiled("1.9.0", tmp_path / "a"), _compiled("1.16.0", tmp_path / "b")
    changed = {
        (node, name): (old[node]["inputs"][name], value)
        for node in new
        for name, value in new[node]["inputs"].items()
        if old[node]["inputs"][name] != value and name not in {"image", "filename_prefix"}
    }
    assert old.keys() == new.keys()
    assert changed == {("18", "steps"): (6, 18), ("18", "end_at_step"): (2, 6)}
    assert [(p["start_at_step"], p["end_at_step"], p["steps"]) for p in _step_ranges(new)] == [
        (0, 6, 18),
        (2, 4, 6),
        (4, 6, 6),
    ]


def _step_ranges(graph: dict[str, Any]) -> list[dict[str, Any]]:
    return [graph[node]["inputs"] for node in ("18", "13", "14")]


def test_the_clean_version_fixes_the_step_counts_and_keeps_the_other_controls(
    tmp_path: Path,
) -> None:
    spec = _spec("1.16.0")
    assert [control["name"] for control in operator_controls(spec)] == [
        "high_noise_end",
        "first_pass_cfg",
    ]
    graph = _compiled("1.16.0", tmp_path, {"high_noise_end": 3, "first_pass_cfg": 4.0})
    assert graph["13"]["inputs"]["end_at_step"] == graph["14"]["inputs"]["start_at_step"] == 3
    assert graph["18"]["inputs"]["cfg"] == 4.0
    assert spec.is_experimental and spec.backend_defaults["make_video_default"] is False
    base = _spec("1.9.0").backend_defaults
    for same in ("frame_count_policy", "source_preparation"):
        assert spec.backend_defaults[same] == base[same]
