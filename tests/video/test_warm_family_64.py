"""WARM-FAMILY-64: a held Comfy process serves other workflows only when their resident runtime is the same."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Any

import pytest

from src.video.comfy_warm_family import claim_key, resident_identity
from src.video.workflow_registry import build_default_workflow_registry
from tests.video.test_vid_warm_373_a14b_reuse import (  # noqa: F401 - _no_encode is a fixture
    _a14b_backend,
    _client,
    _no_encode,
    _run,
    _slot,
)

_A14B = "wan22_i2v_a14b_4step_full_picture_standard_v1"
_FLF = "wan22_i2v_a14b_flf_v1"
_CK = "wan22_i2v_a14b_4step_full_picture_v1"
_SVI = "wan22_i2v_a14b_svi"


def _spec(workflow_id: str, version: str) -> Any:
    return build_default_workflow_registry().get(workflow_id, version, allow_experimental=True)


class _Held:
    def __init__(self, spec: Any, runtime: str = "comfy") -> None:
        self.entry = {"runtime": runtime, "key": [spec.workflow_id, spec.workflow_version]}

    def snapshot(self) -> dict[str, Any]:
        return self.entry


def _claim_key(job: Any, holder: Any, runtime: str = "comfy") -> tuple[str, str]:
    return claim_key(job, _Held(holder, runtime), build_default_workflow_registry())


@pytest.mark.parametrize("job", [(_FLF, "1.2.0"), ("wan22_i2v_a14b_4step_v1", "1.4.0")])
def test_the_same_files_and_launch_claim_the_holders_key(job: tuple[str, str]) -> None:
    holder = _spec(_A14B, "1.1.0")

    assert _claim_key(_spec(*job), holder) == (_A14B, "1.1.0")


@pytest.mark.parametrize(
    "job",
    [
        (_CK, "1.2.0"),  # CK attention
        (_SVI, "1.0.0"),  # two more adapter files
        ("wan_animate2_drive_i2v_v1", "1.4.0"),
        ("wan_animate2_drive_i2v_v1", "1.5.0"),  # pose cache: never held
    ],
)
def test_another_runtime_claims_its_own_key(job: tuple[str, str]) -> None:
    assert _claim_key(_spec(*job), _spec(_A14B, "1.1.0")) == job


def test_the_image_sides_hold_is_never_claimed_by_a_video_job() -> None:
    job = _spec(_FLF, "1.2.0")

    assert _claim_key(job, _spec(_A14B, "1.1.0"), runtime="sdxl") == (_FLF, "1.2.0")


@pytest.mark.parametrize("change", ["digest", "shift", "flags", "no_digest", "no_grace"])
def test_a_later_version_that_differs_is_not_shared(change: str) -> None:
    base = _spec(_A14B, "1.1.0")
    defaults = deepcopy(base.backend_defaults)
    files = defaults["provenance"]["files"]
    name = next(iter(files))
    if change == "digest":
        files[name] = "0" * 64
    elif change == "no_digest":
        del files[name]
    elif change == "shift":
        for node in defaults["prompt_template"].values():
            if node["class_type"] == "ModelSamplingSD3":
                node["inputs"]["shift"] = 8.0
    elif change == "flags":
        defaults["runtime_policy"]["required_launch_flags"] = []
    else:
        del defaults["runtime_policy"]["keep_warm_between_jobs_seconds"]
    later = replace(base, backend_defaults=defaults)

    assert resident_identity(later) != resident_identity(base)


@pytest.mark.usefixtures("_no_encode")
def test_a_start_and_end_job_is_warm_on_the_process_make_video_held(tmp_path) -> None:
    slot, _, _ = _slot()
    backend = _a14b_backend(_client(tmp_path), tmp_path, warm_hold=slot)
    _run(backend, tmp_path, "job-1")  # the unchanged A14B graph, standard attention
    holder = tuple(slot.snapshot()["key"])
    manager = backend.fake_manager

    key = claim_key(_spec(_FLF, "1.2.0"), slot, build_default_workflow_registry())
    claim = slot.claim(runtime="comfy", key=key, current_pid=lambda: manager.pid)

    assert claim.warm and claim.to_dict()["held_key"] == list(holder)
    assert manager.stops == 0
