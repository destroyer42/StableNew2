"""CODE-HEALTH slice 4: the reprocess config and image baseline, pinned before they become pure builders.

Every case runs the controller's builder on a fully built ``AppController`` and compares the config and the
operator-log lines with ``tests/data/reprocess_config_ch4.json``. Set ``CH4_WRITE_GOLDEN=1`` to rewrite that file;
it was written once from the code before the move.
"""

from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest

from src.queue.job_model import Job
from tests.helpers.app_controller_factory import make_test_app_controller
from tests.helpers.own_settings import require_own_settings

_GOLDEN = Path(__file__).resolve().parents[1] / "data" / "reprocess_config_ch4.json"
_WRITE = os.environ.get("CH4_WRITE_GOLDEN") == "1"

_STAGE_SETS = [
    list(combo)
    for size in range(4)
    for combo in itertools.combinations(["img2img", "adetailer", "upscale"], size)
]

_FULL = {
    "cfg_scale": 5.5,
    "sampler_name": "Euler a",
    "steps": 31,
    "scheduler": "Exponential",
    "img2img": {
        "steps": 12,
        "cfg_scale": 4.0,
        "denoising_strength": 0.45,
        "width": 768,
        "height": 1024,
    },
    "adetailer": {
        "adetailer_model": "face_yolov8n.pt",
        "adetailer_confidence": 0.4,
        "adetailer_dilate": 8,
        "adetailer_denoise": 0.33,
        "adetailer_steps": 20,
        "adetailer_cfg": 6.5,
        "adetailer_sampler": "DPM++ SDE",
        "adetailer_prompt": "a face",
        "adetailer_negative_prompt": "a bad face",
    },
    "upscale": {
        "upscaler": "R-ESRGAN 4x+",
        "upscale_by": 1.5,
        "tile_size": 256,
        "denoising_strength": 0.2,
    },
}

# Falsy values that the builder replaces through "or" rather than .get defaults.
_FALSY = {
    "steps": 0,
    "img2img": {"sampler_name": "Heun"},
    "adetailer": {
        "adetailer_steps": None,
        "adetailer_cfg": 0,
        "adetailer_sampler": "",
        "adetailer_denoise": None,
    },
    "upscale": {"upscale_by": None, "upscale_factor": 3.0},
}

_SOURCES: dict[str, dict[str, Any]] = {"empty": {}, "full": _FULL, "falsy": _FALSY}


def _controller(logs: list[str]) -> Any:
    controller = make_test_app_controller()
    controller._append_log = logs.append
    return controller


def _run_case(case: str) -> dict[str, Any]:
    branch, source_name, stages_key = case.split("|")
    stages = [] if stages_key == "-" else stages_key.split("+")
    logs: list[str] = []
    controller = _controller(logs)
    if branch == "override":
        controller.override_pack_config_enabled = True
        controller._collect_current_stage_configs = lambda: _SOURCES[source_name]
    elif branch == "override-raises":
        controller.override_pack_config_enabled = True

        def _raise() -> dict[str, Any]:
            raise RuntimeError("stage cards unreadable")

        controller._collect_current_stage_configs = _raise
        controller.packs = [SimpleNamespace(name="pack-a", config=_SOURCES[source_name])]
        controller._selected_pack_index = 0
    elif branch == "override-partial":
        # Globals are read, then a stage sub-config that is not a dict raises; the pack path then fills the rest.
        controller.override_pack_config_enabled = True
        controller._collect_current_stage_configs = lambda: {
            "cfg_scale": 9.0,
            "steps": 50,
            "adetailer": {"adetailer_denoise": 0.9, "adetailer_steps": 40, "adetailer_cfg": 8.0},
            "upscale": None,
        }
        controller.packs = [SimpleNamespace(name="pack-b", config=_SOURCES[source_name])]
        controller._selected_pack_index = 0
    elif branch == "pack":
        controller.packs = [SimpleNamespace(name="pack-c", config=_SOURCES[source_name])]
        controller._selected_pack_index = 0
    elif branch == "pack-none-config":
        controller.packs = [SimpleNamespace(name="pack-d", config=None)]
        controller._selected_pack_index = 0
    elif branch == "no-pack":
        pass
    else:  # pragma: no cover - a typo in the case table
        raise AssertionError(branch)
    config = controller.build_reprocess_config(stages)
    return {"config": config, "log": logs}


def _cases() -> list[str]:
    cases: list[str] = []
    for stages in _STAGE_SETS:
        key = "+".join(stages) or "-"
        for source in _SOURCES:
            cases.append(f"override|{source}|{key}")
            cases.append(f"pack|{source}|{key}")
        cases.append(f"override-raises|full|{key}")
        cases.append(f"pack-none-config|-|{key}")
        cases.append(f"no-pack|-|{key}")
    for stages in (["img2img", "adetailer", "upscale"], ["adetailer", "upscale"], ["upscale"]):
        for source in ("empty", "falsy"):
            cases.append(f"override-partial|{source}|{'+'.join(stages)}")
    return cases


_CASES = _cases()


def _golden() -> dict[str, Any]:
    if not _GOLDEN.exists():
        return {}
    return json.loads(_GOLDEN.read_text(encoding="utf-8"))


def test_the_golden_file_covers_every_case(tmp_path: Path) -> None:
    if _WRITE:
        require_own_settings(tmp_path)
        recorded = {case: _run_case(case) for case in _CASES}
        recorded.update({f"baseline|{name}": _run_baseline(name) for name in _BASELINES})
        _GOLDEN.write_text(json.dumps(recorded, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    assert sorted(_golden()) == sorted([*_CASES, *(f"baseline|{name}" for name in _BASELINES)])


@pytest.mark.parametrize("case", _CASES)
def test_reprocess_config(case: str) -> None:
    golden = _golden()
    assert _run_case(case) == golden[case]


# --- the image baseline ---------------------------------------------------------------------------------------------

_PAYLOAD = {
    "job_id": "parent-1",
    "stage": "txt2img",
    "generation": {"model": "modelA.safetensors", "vae": "vaeA"},
    "stage_manifest": {
        "stage": "adetailer",
        "config": {"prompt": "config prompt", "negative_prompt": "config negative", "steps": 30},
        "final_prompt": "final prompt",
    },
}

_BASELINES: dict[str, Any] = {
    "full": SimpleNamespace(status="ok", payload=_PAYLOAD),
    "unknown model from parent": SimpleNamespace(
        status="ok",
        payload={
            **_PAYLOAD,
            "generation": {"model": "Unknown", "vae": "N/A"},
            "stage_manifest": {"config": {}},
        },
    ),
    "unknown model, no parent": SimpleNamespace(
        status="ok", payload={"generation": {"model": "n/a"}, "prompt": "top prompt"}
    ),
    "non-dict parts": SimpleNamespace(
        status="ok",
        payload={"stage": "img2img", "generation": "x", "stage_manifest": {"config": "y"}},
    ),
    "missing": SimpleNamespace(status="missing", payload=None),
    "not a dict": SimpleNamespace(status="ok", payload=["x"]),
    "reader raises": RuntimeError("unreadable"),
}


def _run_baseline(name: str) -> Any:
    controller = make_test_app_controller()
    parent = Job(job_id="parent-1")
    parent.snapshot = {"base_model": "parentModel.safetensors"}
    controller.job_service.job_queue.get_job = (
        lambda job_id: parent if job_id == "parent-1" else None
    )
    outcome = _BASELINES[name]
    reader = (
        Mock(side_effect=outcome) if isinstance(outcome, Exception) else Mock(return_value=outcome)
    )
    with patch("src.utils.image_metadata.extract_embedded_metadata", reader):
        return controller.extract_reprocess_baseline(Path("image.png"))


@pytest.mark.parametrize("name", list(_BASELINES))
def test_reprocess_baseline(name: str) -> None:
    golden = _golden()
    assert _run_baseline(name) == golden[f"baseline|{name}"]
