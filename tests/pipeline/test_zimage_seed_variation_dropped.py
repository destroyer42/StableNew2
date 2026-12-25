"""A working subseed strength left on from another model must not stop a Z-Image job (owner-reported).

The strength and its seed now run (VARIATION-SEED-REST); a seed resize, which Z-Image has no use for, is switched off.

Add to Job freezes the stage cards into the draft without judging them; the compile that follows (Preview and Add to
Queue) is the one place that does. These tests walk that chain: capture, compile, submit, backend admission.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from src.controller.app_controller_services.gui_config_service import (
    PackDraftConfig,
    build_stage_overrides,
)
from src.controller.app_controller_services.pack_draft_service import build_pack_config
from src.controller.pipeline_controller import PipelineController
from src.gui_v2.adaptation_notice import compact_adaptation_notice
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_PROFILE_V8,
    ZImageProfileError,
    project_zimage_wire_payload,
    validate_zimage_config,
)
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from tests.image_backends.test_forge_zimage_profile import config as profile_config
from tests.pipeline.test_zimage_compile_policy import _pack

VARIATION = {"subseed": 77, "subseed_strength": 0.5}


def _captured_entry(tmp_path, monkeypatch, *, from_stage_cards: bool):
    """One draft entry as Add to Job freezes it, with variation set on the stage cards or saved in the pack."""

    builder, entry, _path, _original = _pack(tmp_path, monkeypatch)
    pack_config = copy.deepcopy(builder._config_manager._config)
    overrides = None
    if from_stage_cards:
        overrides = build_stage_overrides({"txt2img": {**pack_config["txt2img"], **VARIATION}})
    else:
        pack_config["txt2img"].update(VARIATION, seed_resize_from_h=512, seed_resize_from_w=512)
        builder._config_manager._config = pack_config
    draft = PackDraftConfig(
        base_config={},
        global_prompt_policy={
            "positive_enabled": False,
            "positive_text": "",
            "negative_enabled": False,
            "negative_text": "",
        },
        stage_overrides=overrides,
    )
    entry.config_snapshot = build_pack_config(
        draft, pack_config, {"txt2img": True}, {"enabled": False}
    )
    assert (
        entry.config_snapshot["txt2img"]["subseed_strength"] == 0.5
    )  # Add to Job accepts it unchanged
    return builder, entry


@pytest.mark.parametrize("from_stage_cards", [True, False])
def test_draft_with_variation_compiles_submits_and_passes_admission(
    tmp_path, monkeypatch, from_stage_cards
):
    builder, entry = _captured_entry(tmp_path, monkeypatch, from_stage_cards=from_stage_cards)
    captured = copy.deepcopy(entry.config_snapshot)

    (record,) = builder.build_jobs([entry])  # the Preview compile

    assert {key: record.config[key] for key in VARIATION} == VARIATION
    assert record.config.get("seed_resize_from_h") in (None, -1, 0)
    assert record.config.get("seed_resize_from_w") in (None, -1, 0)
    assert (
        entry.config_snapshot == captured
    )  # the draft keeps the operator's value; only the job differs

    queued: list = []
    controller = SimpleNamespace(
        _split_queueable_records=lambda records: (list(records), []),
        _submit_normalized_jobs=lambda records, **_: queued.extend(records) or len(records),
    )
    assert PipelineController.submit_preview_jobs_to_queue(controller, records=[record]) == 1
    ForgeWebUIImageBackend().validate_njr_intent(
        queued[0], ["txt2img"]
    )  # the authority at run time

    manifest = record.provenance.metadata["prompt_adaptation"]
    changed = {
        op["details"]["setting"]: op["details"]
        for op in manifest["operations"]
        if op["code"] == "profile_value_normalized"
    }
    assert not set(VARIATION) & set(changed)
    if not from_stage_cards:
        assert changed["seed_resize_from_h"]["to"] == changed["seed_resize_from_w"]["to"] == -1
        assert "seed_resize" in compact_adaptation_notice(manifest)  # the operator is told


def test_generic_builder_preparation_drops_seed_resize_and_records_it():
    data = profile_config(subseed_strength=0.3, seed_resize_from_w=768)
    effective = prepare_effective_config(data)

    assert (
        effective.config["subseed_strength"] == 0.3 and effective.config["seed_resize_from_w"] == -1
    )
    assert effective.config["seed"] == 42  # the main seed is the operator's
    assert {change["setting"] for change in effective.normalizations} == {"seed_resize_from_w"}


def test_the_request_carries_a_variation_and_is_unchanged_without_one():
    """Forge gets the two fields only at a strength above 0, so every other job sends the request it always sent."""

    options = {
        "image": {"backend_id": "forge_webui", "model_profile": ZIMAGE_PROFILE_V8.reference()}
    }
    settings = {"model": ZIMAGE_PROFILE_V8.transformer.filename, "backend_options": options}
    wire = {
        "prompt": "a teapot", "negative_prompt": "", "seed": 5, "steps": 9, "sampler_name": "Euler",
        "scheduler": "Beta", "cfg_scale": 1.0, "width": 1024, "height": 1024, "batch_size": 1, "n_iter": 1,
    }  # fmt: skip

    def sent(**values):
        return project_zimage_wire_payload(settings, {**wire, **values}, prompt="a teapot")

    assert sent(subseed=77, subseed_strength=0.0) == sent()
    assert sent(**VARIATION) == {**sent(), **VARIATION}


def test_settings_that_are_already_off_are_not_reported():
    data = profile_config(
        subseed=-1, subseed_strength=0, seed_resize_from_h=0, seed_resize_from_w=-1
    )
    assert prepare_effective_config(data).normalizations == ()


def test_other_models_keep_their_variation():
    data = {
        "model": "sdxl.safetensors",
        "subseed": 77,
        "subseed_strength": 0.5,
        "seed_resize_from_h": 512,
    }
    assert prepare_effective_config(dict(data)).config == data


@pytest.mark.parametrize("change", [{"subseed_strength": 1.5}, {"seed_resize_from_h": 512}])
def test_validator_still_refuses_an_unprojected_conflict(change):
    with pytest.raises(ZImageProfileError):
        validate_zimage_config(profile_config(**change))
