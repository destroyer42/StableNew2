"""LORA-ID-08: the face pass keeps the character LoRA when the owner opts in (default off)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.pipeline import adetailer_character_lora as keep
from tests.pipeline.test_adetailer_canonical_160 import (
    FROZEN_SETTINGS,
    _dispatch,
    _isolated,  # noqa: F401  (autouse fixture)
    _record,
    _roundtrip,
)
from tests.pipeline.test_pipeline_runner import _with_workload

MAIN = "portrait of mia, <lora:mia_v2:0.8> studio light"


def _run(tmp_path, settings, positive=MAIN):
    record, _ = _record(tmp_path, {**FROZEN_SETTINGS, **settings})
    record = _with_workload(record, positive_prompt=positive, intent_config={})
    record = replace(
        record, workload=replace(record.workload, config={"prompt_optimizer": {"enabled": False}})
    )
    result, args = _dispatch(tmp_path, _roundtrip(record))
    assert result.success
    return args[2]


def test_helper_appends_missing_tags_once_and_keeps_weights():
    assert keep.with_character_lora("", MAIN) == "<lora:mia_v2:0.8>"
    out = keep.with_character_lora("detailed face", MAIN + " <lora:mia_v2:0.8>")
    assert out == "detailed face, <lora:mia_v2:0.8>"
    assert keep.with_character_lora("face <lora:mia_v2:0.8>", MAIN) == "face <lora:mia_v2:0.8>"
    assert keep.with_character_lora("face", "no tags here") == "face"


def test_flag_is_off_unless_explicit():
    assert not keep.keep_character_lora({})
    assert not keep.keep_character_lora({keep.KEY: False})
    assert keep.keep_character_lora({keep.KEY: True})


def test_off_the_face_prompt_has_no_extra_tag(tmp_path):
    face = _run(tmp_path, {"adetailer_prompt": "detailed face"})
    assert face["ad_prompt"] == "detailed face"
    assert face["ad_denoising_strength"] != 0.3


def test_on_an_explicit_face_prompt_gets_the_tag_and_denoise_is_point_three(tmp_path):
    face = _run(tmp_path, {"adetailer_prompt": "detailed face", keep.KEY: True})
    assert face["ad_prompt"] == "detailed face, <lora:mia_v2:0.8>"
    assert face["ad_denoising_strength"] == 0.3


def test_on_with_empty_face_prompt_tag_is_present_once(tmp_path):
    face = _run(tmp_path, {keep.KEY: True})
    assert face["ad_prompt"].count("<lora:mia_v2:0.8>") == 1


def test_on_a_job_denoise_wins(tmp_path):
    face = _run(tmp_path, {keep.KEY: True, "adetailer_denoise": 0.45})
    assert face["ad_denoising_strength"] == 0.45


def test_hands_pass_untouched(tmp_path):
    record, _ = _record(
        tmp_path,
        {
            **FROZEN_SETTINGS,
            keep.KEY: True,
            "enable_hands_pass": True,
            "adetailer_hands_prompt": "hands",
        },
    )
    record = _with_workload(record, positive_prompt=MAIN, intent_config={})
    record = replace(
        record, workload=replace(record.workload, config={"prompt_optimizer": {"enabled": False}})
    )
    _result, args = _dispatch(tmp_path, _roundtrip(record))
    assert args[3]["ad_prompt"] == "hands"


@pytest.mark.parametrize("on", [True, False])
def test_pack_job_records_the_opt_in_in_provenance_and_stage(tmp_path, on):
    import json

    from src.controller.pipeline_controller import PipelineController
    from src.gui.app_state_v2 import AppStateV2, PackJobEntry
    from src.utils.config import ConfigManager
    from tests.pipeline.test_prompt_pack_job_builder import _write_native_pack

    manager = ConfigManager(
        presets_dir=tmp_path / "presets",
        packs_dir=tmp_path / "packs",
        global_prompt_dir=tmp_path / "prompts",
    )
    manager.packs_dir.mkdir(exist_ok=True)
    path = _write_native_pack(manager.packs_dir / "p.json", text="portrait of mia")
    document = json.loads(path.read_text(encoding="utf-8"))
    face = {"enable_face_pass": True}
    if on:
        face[keep.KEY] = True
    document["preset_data"] = {
        "adetailer": face,
        "pipeline": {"adetailer_enabled": True},
        "prompt_optimizer": {"enabled": False},
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    state = AppStateV2()
    controller = PipelineController(app_state=state, config_manager=manager)
    state.job_draft.packs = [
        PackJobEntry(
            pack_id=path.name,
            config_snapshot={},
            pack_name="P",
            pack_row_index=0,
            stage_flags={"txt2img": True, "adetailer": True},
            randomizer_metadata={"enabled": False},
        )
    ]
    controller.refresh_preview_from_state()
    job = list(state.preview_jobs)[0]
    stage = next(s for s in job.stage_chain if s.stage_type == "adetailer")
    assert job.provenance.metadata.get(keep.PROVENANCE_KEY) is (True if on else None)
    assert stage.extra.get(keep.KEY) is (True if on else None)
