"""VIDEO-06A: the experimental A14B long-clip versions 1.10.0 and 1.11.0 and the RIFLEx node.

Deterministic and GPU-free: catalog, compiled graph, controls, frame counts and the node's arithmetic. It shows
nothing about loops, drift or quality.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest

from src.video.owned_comfy_nodes import load_owned_nodes, repository_node_bytes
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID
from src.video.workflow_catalog_wan_a14b_long import (
    WAN_A14B_CONTEXT_NODE,
    WAN_A14B_LONG_RIFLEX_VERSION,
    WAN_A14B_LONG_VERSION,
    WAN_A14B_RIFLEX_FILE,
    WAN_A14B_RIFLEX_NODE,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_controls import operator_controls, resolve_operator_controls
from src.video.workflow_frame_count import legal_frame_counts
from src.video.workflow_registry import build_default_workflow_registry
from tests.helpers.owned_comfy_node import OWNED_NODES, load_owned_node
from tests.video.test_vid_clip_370_candidate_specs import _a14b_request

VERSIONS = (WAN_A14B_LONG_VERSION, WAN_A14B_LONG_RIFLEX_VERSION)


def _spec(version: str):
    return build_default_workflow_registry().get(WAN_A14B_ID, version, allow_experimental=True)


def _compiled(
    version: str, tmp: Path, controls: dict[str, Any] | None = None, frames: int = 161
) -> dict[str, Any]:
    spec = _spec(version)
    request = _a14b_request(tmp, version=version)
    request.stage_config["frame_count"] = frames
    request.stage_config["operator_controls"] = resolve_operator_controls(
        spec, {"operator_controls": controls or {}}
    )
    return WorkflowCompiler().compile(spec, request).backend_payload["prompt"]


def _windows(graph: dict[str, Any]) -> list[dict[str, Any]]:
    return [n["inputs"] for n in graph.values() if n["class_type"] == WAN_A14B_CONTEXT_NODE]


@pytest.mark.parametrize("version", VERSIONS)
def test_experimental_opt_in_and_frame_counts_are_161_and_241(version: str) -> None:
    registry = build_default_workflow_registry()
    spec = _spec(version)

    assert spec.is_experimental and spec.backend_defaults["make_video_default"] is False
    with pytest.raises(KeyError, match="explicit experimental opt-in"):
        registry.get(WAN_A14B_ID, version)
    assert legal_frame_counts(spec) == [161, 241]
    assert spec.backend_defaults["frame_count_policy"]["default"] == 161


def test_both_versions_are_registered_and_the_older_ones_are_untouched() -> None:
    listed = build_default_workflow_registry().list_versions(WAN_A14B_ID)
    assert set(VERSIONS) <= set(listed) and "1.9.0" in listed
    assert legal_frame_counts(_spec("1.0.0"))[-1] == 121


@pytest.mark.parametrize("version", VERSIONS)
def test_each_expert_samples_through_context_windows_that_retain_the_first_frame(
    version: str, tmp_path: Path
) -> None:
    graph = _compiled(version, tmp_path, {"context_length": 61, "context_overlap": 16})

    windows = _windows(graph)
    assert len(windows) == 2
    for inputs in windows:
        assert inputs["retain_first_frame"] is True
        assert (inputs["context_length"], inputs["context_overlap"]) == (61, 16)
    assert {graph[k]["inputs"]["model"][0] for k in ("13", "14")} == {
        k for k, n in graph.items() if n["class_type"] == WAN_A14B_CONTEXT_NODE
    }
    assert graph["10"]["inputs"]["length"] == 161


def test_1_10_0_is_stock_nodes_only_and_declares_no_owned_node() -> None:
    kinds = {d.dependency_kind for d in _spec(WAN_A14B_LONG_VERSION).dependency_specs}
    assert "owned_node" not in kinds
    assert not any(
        d.locator == WAN_A14B_RIFLEX_NODE for d in _spec(WAN_A14B_LONG_VERSION).dependency_specs
    )
    assert "riflex_k" not in {c["name"] for c in operator_controls(_spec(WAN_A14B_LONG_VERSION))}


def test_1_11_0_declares_the_owned_node_with_the_riflex_control_off_by_default(
    tmp_path: Path,
) -> None:
    spec = _spec(WAN_A14B_LONG_RIFLEX_VERSION)
    owned = [d for d in spec.dependency_specs if d.dependency_kind == "owned_node"]
    assert [(d.locator, d.version_hint) for d in owned] == [
        (WAN_A14B_RIFLEX_NODE, WAN_A14B_RIFLEX_FILE)
    ]
    control = next(c for c in operator_controls(spec) if c["name"] == "riflex_k")
    assert control["default"] == 0

    graph = _compiled(WAN_A14B_LONG_RIFLEX_VERSION, tmp_path)
    patches = [n["inputs"] for n in graph.values() if n["class_type"] == WAN_A14B_RIFLEX_NODE]
    assert [(p["k"], p["length"]) for p in patches] == [(0, 161)] * 2
    sampling = graph["5"]["inputs"]["model"][0], graph["6"]["inputs"]["model"][0]
    assert {graph[s]["class_type"] for s in sampling} == {WAN_A14B_RIFLEX_NODE}


def test_the_owned_node_file_is_listed_in_the_contract_at_its_hash() -> None:
    import hashlib

    digest = hashlib.sha256(repository_node_bytes(OWNED_NODES / WAN_A14B_RIFLEX_FILE)).hexdigest()
    assert load_owned_nodes()[WAN_A14B_RIFLEX_FILE] == digest


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize(
    "controls",
    [
        {"context_length": 45},
        {"context_length": 85},
        {"context_overlap": 4},
        {"context_overlap": 36},
    ],
)
def test_window_controls_refuse_values_outside_the_safe_ranges(
    version: str, controls: dict
) -> None:
    with pytest.raises(ValueError):
        resolve_operator_controls(_spec(version), {"operator_controls": controls})


def test_every_allowed_window_pair_advances_by_at_least_17_frames() -> None:
    by_name = {c["name"]: c for c in operator_controls(_spec(WAN_A14B_LONG_VERSION))}
    assert by_name["context_length"]["minimum"] - by_name["context_overlap"]["maximum"] >= 17
    assert by_name["context_length"]["default"] - by_name["context_overlap"]["default"] >= 17


def test_riflex_control_range_is_whole_numbers_from_off() -> None:
    spec = _spec(WAN_A14B_LONG_RIFLEX_VERSION)
    with pytest.raises(ValueError):
        resolve_operator_controls(spec, {"operator_controls": {"riflex_k": 23}})
    with pytest.raises(ValueError):
        resolve_operator_controls(spec, {"operator_controls": {"riflex_k": 1.5}})
    assert resolve_operator_controls(spec, {"operator_controls": {"riflex_k": 6}})["riflex_k"] == 6


# --- the node's arithmetic (no ComfyUI) -----------------------------------------------------------------------------


@pytest.fixture
def riflex(monkeypatch: pytest.MonkeyPatch):
    return load_owned_node(OWNED_NODES / WAN_A14B_RIFLEX_FILE, monkeypatch)


def test_off_leaves_every_frequency_and_the_model_alone(riflex) -> None:
    stock = riflex.temporal_omega(44, 10000.0, 0, 41)
    assert stock[0] == 1.0 and len(stock) == 22
    assert stock == sorted(stock, reverse=True)
    sentinel = object()
    assert riflex.StableNewRiflexPatch().apply(sentinel, 0, 161) == (sentinel,)


def test_only_the_chosen_frequency_is_lowered_to_0_9_turns_over_the_clip(riflex) -> None:
    stock = riflex.temporal_omega(44, 10000.0, 0, 41)
    lowered = riflex.temporal_omega(44, 10000.0, 6, 41)
    assert lowered[5] == pytest.approx(0.9 * 2 * math.pi / 41)
    assert [v for i, v in enumerate(lowered) if i != 5] == [
        v for i, v in enumerate(stock) if i != 5
    ]


def test_latent_frames_follow_the_4n_plus_1_rule_and_bad_input_is_refused(riflex) -> None:
    assert [riflex.latent_frames(n) for n in (81, 161, 241)] == [21, 41, 61]
    for bad in (0, 82):
        with pytest.raises(riflex.RiflexRefused):
            riflex.latent_frames(bad)
    with pytest.raises(riflex.RiflexRefused, match="between 0 and 22"):
        riflex.temporal_omega(44, 10000.0, 23, 41)
