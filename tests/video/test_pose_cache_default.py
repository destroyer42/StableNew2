"""The Animate-2 pose cache's starting value per host, and that a cache-version job is never held warm."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.video.comfy_workflow_backend import _keep_warm_seconds
from src.video.pose_cache_default import declared_ram_class, pose_cache_default
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_CACHE_VERSION,
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
    WAN_ANIMATE2_DRIVE_ID,
    build_wan_animate2_specs,
)

GIB = 1024**3


def _host(tmp_path: Path, content: str | None) -> Path:
    path = tmp_path / "declared_host.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    return path


def _declared(ram_class: str) -> str:
    return json.dumps({"ram": {"host_class": ram_class}})


@pytest.mark.parametrize(("ram_class", "on"), [("ram_64gb", True), ("ram_48gb", False)])
def test_the_declared_ram_class_decides(tmp_path, ram_class: str, on: bool) -> None:
    host = _host(tmp_path, _declared(ram_class))
    # The declaration wins over what the machine measures.
    measured = 32 * GIB if on else 64 * GIB
    assert declared_ram_class(host) == ram_class
    assert pose_cache_default(host_file=host, total_ram_bytes=measured) is on


@pytest.mark.parametrize("content", [None, "not json", "{}", '{"ram": 3}', _declared("")])
def test_without_a_declaration_the_measured_ram_decides(tmp_path, content: str | None) -> None:
    host = _host(tmp_path, content)

    assert declared_ram_class(host) == "unknown"
    assert pose_cache_default(host_file=host, total_ram_bytes=int(63.8 * GIB))
    assert pose_cache_default(host_file=host, total_ram_bytes=56 * GIB)
    assert not pose_cache_default(host_file=host, total_ram_bytes=48 * GIB)


@pytest.mark.parametrize(
    ("workflow_id", "version", "held"),
    [
        (WAN_ANIMATE2_DRIVE_ID, "1.4.0", True),
        (WAN_ANIMATE2_DRIVE_ID, "1.5.0", False),
        (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION, True),
        (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_CACHE_VERSION, False),
    ],
)
def test_a_pose_cache_job_is_never_held_warm(workflow_id: str, version: str, held: bool) -> None:
    """Its cache slot is keyed on the pose latents only: a warm ComfyUI could serve it to another prompt."""

    [spec] = [
        s
        for s in build_wan_animate2_specs()
        if (s.workflow_id, s.workflow_version) == (workflow_id, version)
    ]
    assert (_keep_warm_seconds(spec) > 0) is held
