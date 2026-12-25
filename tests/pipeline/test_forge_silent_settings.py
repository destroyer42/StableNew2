"""FORGE-SILENT-SETTINGS: settings the WebUI engines used to leave out without a word now work, or are named."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.gui_v2.adaptation_notice import (
    compact_adaptation_notice,
    manifest_from_effective_configuration,
)
from src.gui_v2.effective_settings import _adjustments
from src.image_backends.image_backend_types import ImageExecutionRequest
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from src.pipeline.hires_steps_limit import cap_hires_steps
from src.pipeline.pipeline_runner import PipelineRunner
from src.utils.shared_ranges import MAX_STEPS
from tests.golden.test_njr_golden_p4_2 import GOLDEN_DIR
from tests.golden.test_webui_requests_unchanged import requests_of
from tests.pipeline.test_unread_settings import _sent, _words

SDXL = "juggernautXL_v9.safetensors"


# --- picture to picture ------------------------------------------------------------------------


def test_picture_to_picture_sends_the_variation_seed(tmp_path: Path, monkeypatch) -> None:
    sent = _sent("img2img", {"subseed": 99, "subseed_strength": 0.4}, tmp_path, monkeypatch)
    assert (sent["subseed"], sent["subseed_strength"]) == (99, 0.4)


@pytest.mark.parametrize("settings", [{}, {"subseed": 99}, {"subseed": 99, "subseed_strength": 0}])
def test_without_a_strength_the_request_has_no_variation_at_all(
    settings, tmp_path: Path, monkeypatch
) -> None:
    sent = _sent("img2img", settings, tmp_path, monkeypatch)
    assert not {"subseed", "subseed_strength"} & set(sent)


@pytest.mark.parametrize(
    ("stage", "expected"),
    [({}, (5, 0.2)), ({"subseed": 8, "subseed_strength": 0.0}, (8, 0.0))],
    ids=["the job's", "the stage's own"],
)
def test_the_stages_own_variation_comes_before_the_jobs(stage, expected) -> None:
    request = ImageExecutionRequest(
        backend_id="forge_webui",
        stage_name="img2img",
        stage_config=stage,
        output_dir=Path("unused"),
        execution_config={"subseed": 5, "subseed_strength": 0.2},
    )
    config = WebUIFamilyImageBackend._stage_executor_config(request)
    assert (config["subseed"], config["subseed_strength"]) == expected


def test_the_global_negative_switch_is_followed(tmp_path: Path, monkeypatch) -> None:
    on = _sent("img2img", _words(True), tmp_path, monkeypatch)
    off = _sent("img2img", _words(False), tmp_path, monkeypatch)
    assert "GLOBAL BAD" in on["negative_prompt"]
    assert "GLOBAL BAD" not in off["negative_prompt"]


# --- the adaptive prompt patch -------------------------------------------------------------------


def _with_patch(monkeypatch, patch: dict[str, Any]) -> None:
    def begin(self, *, metadata, **_kwargs):
        metadata["adaptive_refinement"] = {
            "intent": {"enabled": True, "mode": "full"},
            "decision_bundle": {"prompt_patch": patch},
        }
        return {}

    monkeypatch.setattr(PipelineRunner, "_begin_adaptive_refinement", begin)


def _golden(name: str) -> dict[str, Any]:
    stored = json.loads((GOLDEN_DIR / f"{name}.json").read_text(encoding="utf-8"))
    if isinstance(stored, list):
        return stored[0]
    return stored if "stages" in stored else next(iter(stored.values()))


def test_the_adaptive_patch_reaches_the_text_to_image_request(tmp_path: Path, monkeypatch) -> None:
    # The words must not be about a face: this job names no sampler, and the default follows the prompt.
    job = _golden("replay")
    before = requests_of(job, tmp_path, monkeypatch)[0]["payload"]
    _with_patch(monkeypatch, {"add_positive": ["soft morning light"]})
    after = requests_of(job, tmp_path, monkeypatch)[0]["payload"]

    assert "soft morning light" not in before["prompt"] and "soft morning light" in after["prompt"]
    assert {k: v for k, v in after.items() if k != "prompt"} == {
        k: v for k, v in before.items() if k != "prompt"
    }


@pytest.mark.parametrize(
    ("job", "patch"),
    [("replay", {}), ("generic_exact_profile", {"add_positive": ["soft morning light"]})],
    ids=["observe only", "exact profile"],
)
def test_the_request_is_unchanged_without_a_patch_or_with_a_frozen_prompt(
    job, patch, tmp_path: Path, monkeypatch
) -> None:
    before = requests_of(_golden(job), tmp_path, monkeypatch)
    _with_patch(monkeypatch, patch)
    assert requests_of(_golden(job), tmp_path, monkeypatch) == before


# --- the most hires steps --------------------------------------------------------------------------


def _hires(steps: Any, **extra: Any) -> dict[str, Any]:
    values = {"model": SDXL, "enable_hr": True, "hr_second_pass_steps": steps, **extra}
    return {
        **values,
        "txt2img": dict(values),
        "hires_fix": {"enabled": values["enable_hr"], "steps": steps},
        "backend_options": {"image": {"backend_id": "forge_webui"}},
    }


def test_too_many_hires_steps_are_cut_and_the_notice_says_so() -> None:
    effective = prepare_effective_config(_hires(MAX_STEPS + 50))

    config = effective.config
    assert config["hr_second_pass_steps"] == MAX_STEPS
    assert config["txt2img"]["hr_second_pass_steps"] == MAX_STEPS
    assert config["hires_fix"]["steps"] == MAX_STEPS
    assert effective.normalizations == (
        {"setting": "hr_second_pass_steps", "from": MAX_STEPS + 50, "to": MAX_STEPS},
    )
    manifest = manifest_from_effective_configuration(effective.evidence())
    words = f"hires steps {MAX_STEPS + 50} \u2192 {MAX_STEPS} (the most allowed)"
    assert words in compact_adaptation_notice(manifest)
    job = SimpleNamespace(provenance=SimpleNamespace(metadata={"prompt_adaptation": manifest}))
    lines, _summary = _adjustments([job], Mock())
    assert lines == (f"Hires steps: {MAX_STEPS + 50} -> {MAX_STEPS} (the most allowed)",)


@pytest.mark.parametrize(
    "config",
    [_hires(MAX_STEPS), _hires(0), _hires(None), _hires(MAX_STEPS + 50, enable_hr=False)],
    ids=["at the limit", "zero", "unset", "hires off"],
)
def test_other_jobs_are_left_alone(config) -> None:
    before = json.loads(json.dumps(config))
    changes: list[dict[str, Any]] = []
    assert cap_hires_steps(config, changes) == before and changes == []


def test_a_saved_job_over_the_limit_is_cut_when_it_runs() -> None:
    request = ImageExecutionRequest(
        backend_id="forge_webui",
        stage_name="txt2img",
        stage_config={},
        output_dir=Path("unused"),
        execution_config={"enable_hr": True, "hr_second_pass_steps": MAX_STEPS + 1},
    )
    config = WebUIFamilyImageBackend._txt2img_executor_config(request)
    assert config["hr_second_pass_steps"] == MAX_STEPS
    assert request.execution_config["hr_second_pass_steps"] == MAX_STEPS + 1  # the record stays


def test_a_promptpack_over_the_limit_is_cut_and_records_it(tmp_path: Path) -> None:
    from src.gui.app_state_v2 import PackJobEntry
    from src.pipeline.job_builder_v2 import JobBuilderV2
    from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
    from tests.pipeline.test_prompt_pack_job_builder import (
        SequentialIdGenerator,
        StubConfigManager,
        _write_native_pack,
    )

    manager = StubConfigManager(tmp_path)
    manager._config = {
        **_hires(MAX_STEPS + 50),
        "prompt_optimizer": {"enabled": False},
        "pipeline": {"images_per_prompt": 1, "loop_count": 1},
        "randomization": {"enabled": False},
    }
    manager._config["txt2img"].update(steps=20, width=1024, height=1024)
    path = _write_native_pack(manager.packs_dir / "hires.json", text="A lighthouse at dusk.")
    builder = PromptPackNormalizedJobBuilder(
        config_manager=manager,
        job_builder=JobBuilderV2(time_fn=lambda: 1, id_fn=SequentialIdGenerator()),
        packs_dir=manager.packs_dir,
    )
    entry = PackJobEntry(
        pack_id=path.name,
        pack_name="Hires",
        stage_flags={"txt2img": True},
        randomizer_metadata={"enabled": False},
        config_snapshot={},
        pack_row_index=0,
    )

    (record,) = builder.build_jobs([entry])

    assert record.config["hr_second_pass_steps"] == MAX_STEPS
    assert "(the most allowed)" in compact_adaptation_notice(
        record.provenance.metadata["prompt_adaptation"]
    )
