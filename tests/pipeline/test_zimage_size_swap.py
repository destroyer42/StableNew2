"""A pack written for another model's size must not stop a Z-Image job (owner rule 2026-11-30).

Add to Job freezes the stage cards into the draft without judging them; the compile that follows (Preview and send) is
the one place that does. These tests walk that chain: capture, compile, submit, backend admission, wire config.
"""

from __future__ import annotations

import copy
from dataclasses import replace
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
    ZIMAGE_PROFILE_V3,
    ZImageProfileError,
    validate_zimage_config,
    zimage_size_swap,
)
from src.image_backends.model_policy import prepare_candidate_baseline
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from tests.image_backends.test_forge_zimage_profile import config as profile_config
from tests.pipeline.test_zimage_compile_policy import _pack

ASKED = {"width": 576, "height": 1024}
NOTICE = "size 576x1024 → 1024x1024"


@pytest.mark.parametrize("from_stage_cards", [True, False])
def test_draft_with_a_wrong_size_compiles_submits_and_passes_admission(
    tmp_path, monkeypatch, from_stage_cards
):
    builder, entry, path, original = _pack(tmp_path, monkeypatch)
    pack_config = copy.deepcopy(builder._config_manager._config)
    overrides = None
    if from_stage_cards:
        overrides = build_stage_overrides({"txt2img": {**pack_config["txt2img"], **ASKED}})
    else:
        pack_config["txt2img"].update(ASKED)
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
    entry.config_snapshot = build_pack_config(  # Add to Job
        draft, pack_config, {"txt2img": True}, {"enabled": False}
    )
    captured = copy.deepcopy(entry.config_snapshot)
    assert (captured["txt2img"]["width"], captured["txt2img"]["height"]) == (576, 1024)

    (record,) = builder.build_jobs([entry])  # the Preview compile

    assert (record.width, record.height) == (1024, 1024)
    assert (record.config["width"], record.config["height"]) == (1024, 1024)
    assert (
        entry.config_snapshot == captured and path.read_bytes() == original
    )  # only the job differs
    queued: list = []
    controller = SimpleNamespace(
        _split_queueable_records=lambda records: (list(records), []),
        _submit_normalized_jobs=lambda records, **_: queued.extend(records) or len(records),
    )
    assert (
        PipelineController.submit_preview_jobs_to_queue(controller, records=[record]) == 1
    )  # send
    ForgeWebUIImageBackend().validate_njr_intent(
        queued[0], ["txt2img"]
    )  # the authority at run time

    manifest = record.provenance.metadata["prompt_adaptation"]
    sizes = [
        op["details"]
        for op in manifest["operations"]
        if op["code"] == "profile_value_normalized" and op["details"]["setting"] == "size"
    ]
    assert sizes == [{"setting": "size", "from": "576x1024", "to": "1024x1024"}]
    assert NOTICE in compact_adaptation_notice(manifest)  # the operator is told


def test_generic_builder_preparation_swaps_the_size_and_records_it():
    effective = prepare_effective_config(profile_config(**ASKED))

    assert (effective.config["width"], effective.config["height"]) == (1024, 1024)
    assert effective.normalizations == ({"setting": "size", "from": "576x1024", "to": "1024x1024"},)


def test_one_wrong_side_is_swapped_and_named():
    effective = prepare_effective_config(profile_config(width=576))

    assert (effective.config["width"], effective.config["height"]) == (1024, 1024)
    assert effective.normalizations[0]["from"] == "576x1024"


def test_an_allowed_size_is_not_reported():
    assert prepare_effective_config(profile_config(width=1024, height=1024)).normalizations == ()


def test_other_models_keep_their_size():
    data = {"model": "sdxl.safetensors", **ASKED}
    assert prepare_effective_config(dict(data)).config == data


def test_the_notice_names_the_swap_even_when_the_line_is_cut_short():
    codes = (
        "global_positive_composed",
        "negative_prompt_dropped_unsupported",
        "global_negative_not_applied",
        "optimizer_not_applied",
        "break_separator_normalized",
    )
    operations = [{"code": code, "details": {}} for code in codes]
    operations.append(
        {
            "code": "profile_value_normalized",
            "details": {"setting": "size", "from": "576x1024", "to": "1024x1024"},
        }
    )
    assert compact_adaptation_notice({"operations": operations}).startswith(
        "Adapted for target: " + NOTICE
    )


@pytest.mark.parametrize(
    ("asked", "swapped"),
    [
        ((576, 1024), (768, 1024)),
        ((832, 1216), (768, 1024)),
        ((1216, 832), (1024, 768)),
        ((1920, 1080), (1024, 768)),
        ((900, 900), (1024, 1024)),
        ((2048, 2048), (1024, 1024)),
        ((768, 1024), None),  # allowed
        ((0, 1024), None),  # not a size: left for the validator to refuse
        (("wide", 1024), None),
    ],
)
def test_the_swap_takes_the_nearest_aspect_ratio_from_the_profile_list(asked, swapped):
    wider = replace(ZIMAGE_PROFILE_V3, geometries=((768, 1024), (1024, 1024), (1024, 768)))
    assert zimage_size_swap(wider, *asked) == swapped


def test_a_tie_goes_to_1024_square_wherever_it_is_listed():
    profile = replace(ZIMAGE_PROFILE_V3, geometries=((512, 512), (1024, 1024)))
    assert zimage_size_swap(profile, 600, 600) == (1024, 1024)
    mirrored = replace(ZIMAGE_PROFILE_V3, geometries=((512, 1024), (1024, 1024)))
    assert zimage_size_swap(mirrored, 724.0773439350246, 1024) == (1024, 1024)  # halfway


def test_today_the_only_size_is_1024_square():
    assert ZIMAGE_PROFILE_V3.geometries == ((1024, 1024),)
    for asked in ((576, 1024), (1216, 832), (512, 512)):
        assert zimage_size_swap(ZIMAGE_PROFILE_V3, *asked) == (1024, 1024)


@pytest.mark.parametrize("change", [ASKED, {"width": 576}, {"height": "tall"}])
def test_validator_still_refuses_an_unprojected_size(change):
    with pytest.raises(ZImageProfileError, match="conflicts with fixed 1024"):
        validate_zimage_config(profile_config(**change))


def test_a_size_that_is_not_a_number_still_refuses():
    effective = prepare_effective_config(profile_config(width="wide"))
    assert effective.config["width"] == "wide"
    with pytest.raises(ZImageProfileError):
        validate_zimage_config(effective.config)


def test_a_comparison_arm_keeps_the_shared_size():
    prepared = prepare_candidate_baseline(profile_config(**ASKED))
    assert (prepared["width"], prepared["height"]) == (576, 1024)
    with pytest.raises(ZImageProfileError, match="width 576 conflicts"):
        validate_zimage_config(prepared)
