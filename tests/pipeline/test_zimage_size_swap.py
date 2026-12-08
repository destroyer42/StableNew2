"""Z-Image runs at the sizes the model supports, and swaps only a size outside that rule (owner, 2026-11-30).

Add to Job freezes the stage cards into the draft without judging them; the compile that follows (Preview and send) is
the one place that does. These tests walk that chain: capture, compile, submit, backend admission.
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
    ZIMAGE_BF16_PROFILE_V6,
    ZIMAGE_PROFILE_V3,
    ZIMAGE_PROFILE_V7,
    ZImageProfileError,
    latest_zimage_profile,
    validate_zimage_config,
    zimage_size_allowed,
    zimage_size_swap,
)
from src.image_backends.model_policy import prepare_candidate_baseline
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from tests.image_backends.test_forge_zimage_profile import config as profile_config
from tests.pipeline.test_zimage_compile_policy import _pack

#: Not a multiple of 16, so outside the rule; its nearest admitted size is 576x1024.
ASKED = {"width": 570, "height": 1010}
NOTICE = "size 570x1010 \u2192 576x1024"
#: Sizes the owner's packs and the GPU smoke check use.
PORTRAIT_AND_LANDSCAPE = [
    (576, 1024),
    (768, 1024),
    (832, 1216),
    (896, 1152),
    (1216, 832),
    (1024, 576),
    (720, 1280),
    (2048, 2048),
]


def fresh_config(**changes):
    """A configuration naming no profile version, so fresh work freezes the latest."""

    data = profile_config(**changes)
    data["backend_options"] = {"image": {"backend_id": "forge_webui"}}
    return data


def captured_entry(tmp_path, monkeypatch, asked, *, from_stage_cards):
    """One draft entry as Add to Job freezes it, with the size set on the stage cards or saved in the pack."""

    builder, entry, path, original = _pack(tmp_path, monkeypatch)
    builder._config_manager._config.pop(
        "backend_options"
    )  # an ordinary pack names no Z-Image version
    pack_config = copy.deepcopy(builder._config_manager._config)
    overrides = None
    if from_stage_cards:
        overrides = build_stage_overrides({"txt2img": {**pack_config["txt2img"], **asked}})
    else:
        pack_config["txt2img"].update(asked)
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
    frozen = entry.config_snapshot["txt2img"]
    assert (frozen["width"], frozen["height"]) == (asked["width"], asked["height"])
    return builder, entry, path, original


def send(record):
    queued: list = []
    controller = SimpleNamespace(
        _split_queueable_records=lambda records: (list(records), []),
        _submit_normalized_jobs=lambda records, **_: queued.extend(records) or len(records),
    )
    assert PipelineController.submit_preview_jobs_to_queue(controller, records=[record]) == 1
    ForgeWebUIImageBackend().validate_njr_intent(
        queued[0], ["txt2img"]
    )  # the authority at run time
    return queued[0]


def size_changes(record):
    operations = record.provenance.metadata["prompt_adaptation"]["operations"]
    return [
        op["details"]
        for op in operations
        if op["code"] == "profile_value_normalized" and op["details"]["setting"] == "size"
    ]


@pytest.mark.parametrize("from_stage_cards", [True, False])
@pytest.mark.parametrize(("width", "height"), PORTRAIT_AND_LANDSCAPE)
def test_a_supported_size_runs_as_asked(tmp_path, monkeypatch, width, height, from_stage_cards):
    asked = {"width": width, "height": height}
    builder, entry, path, original = captured_entry(
        tmp_path, monkeypatch, asked, from_stage_cards=from_stage_cards
    )

    (record,) = builder.build_jobs([entry])  # the Preview compile

    assert (record.width, record.height) == (width, height)
    assert (record.config["width"], record.config["height"]) == (width, height)
    assert record.backend_options["image"]["model_profile"] == latest_zimage_profile().reference()
    assert size_changes(record) == []
    send(record)
    assert path.read_bytes() == original


@pytest.mark.parametrize("from_stage_cards", [True, False])
def test_a_size_outside_the_rule_is_swapped_with_a_notice(tmp_path, monkeypatch, from_stage_cards):
    builder, entry, path, original = captured_entry(
        tmp_path, monkeypatch, ASKED, from_stage_cards=from_stage_cards
    )
    captured = copy.deepcopy(entry.config_snapshot)

    (record,) = builder.build_jobs([entry])

    assert (record.width, record.height) == (576, 1024)
    assert (
        entry.config_snapshot == captured and path.read_bytes() == original
    )  # only the job differs
    send(record)
    assert size_changes(record) == [{"setting": "size", "from": "570x1010", "to": "576x1024"}]
    assert NOTICE in compact_adaptation_notice(record.provenance.metadata["prompt_adaptation"])


def test_a_pack_that_names_an_older_version_keeps_its_1024_square(tmp_path, monkeypatch):
    builder, entry, _path, _original = _pack(tmp_path, monkeypatch)  # names v1
    entry.config_snapshot = {
        "txt2img": {**builder._config_manager._config["txt2img"], "width": 576, "height": 1024},
        "pipeline": dict(builder._config_manager._config["pipeline"]),
    }
    (record,) = builder.build_jobs([entry])
    assert (record.width, record.height) == (1024, 1024)
    assert size_changes(record) == [{"setting": "size", "from": "576x1024", "to": "1024x1024"}]
    send(record)


def test_the_generic_builder_keeps_a_supported_size_and_swaps_another():
    kept = prepare_effective_config(fresh_config(width=576, height=1024))
    assert (kept.config["width"], kept.config["height"]) == (
        576,
        1024,
    ) and kept.normalizations == ()

    swapped = prepare_effective_config(fresh_config(**ASKED))
    assert (swapped.config["width"], swapped.config["height"]) == (576, 1024)
    assert swapped.normalizations == ({"setting": "size", "from": "570x1010", "to": "576x1024"},)


def test_one_wrong_side_is_swapped_and_named():
    effective = prepare_effective_config(profile_config(width=576))  # names v1
    assert (effective.config["width"], effective.config["height"]) == (1024, 1024)
    assert effective.normalizations[0]["from"] == "576x1024"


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
            "details": {"setting": "size", "from": "570x1010", "to": "576x1024"},
        }
    )
    assert compact_adaptation_notice({"operations": operations}).startswith(
        "Adapted for target: " + NOTICE
    )


def test_fresh_work_freezes_the_versions_that_admit_the_range():
    assert latest_zimage_profile() is ZIMAGE_PROFILE_V7
    assert (
        latest_zimage_profile(ZIMAGE_BF16_PROFILE_V6.transformer.filename) is ZIMAGE_BF16_PROFILE_V6
    )
    for profile in (ZIMAGE_PROFILE_V7, ZIMAGE_BF16_PROFILE_V6):
        rule = profile.size_range
        assert (rule.stride, rule.min_pixels, rule.max_pixels) == (16, 512 * 512, 2048 * 2048)
        assert profile.geometries[0] == (1024, 1024)  # the default
    assert ZIMAGE_PROFILE_V3.size_range is None and ZIMAGE_PROFILE_V3.geometries == ((1024, 1024),)


@pytest.mark.parametrize(
    ("asked", "swapped"),
    [
        ((570, 1010), (576, 1024)),
        ((1000, 1500), (992, 1488)),  # the same 2:3 shape on the stride
        ((256, 256), (512, 512)),  # too few pixels
        ((4096, 4096), (2048, 2048)),  # too many
        ((3840, 2160), (2720, 1536)),
        ((10_000_000, 1), (1024, 1024)),  # no admitted size is near that shape
        ((576, 1024), None),
        ((0, 1024), None),  # not a size: left for the validator to refuse
        (("wide", 1024), None),
        ((float("nan"), 1024), None),
    ],
)
def test_the_swap_takes_the_nearest_supported_shape(asked, swapped):
    result = zimage_size_swap(ZIMAGE_PROFILE_V7, *asked)
    assert result == swapped
    if result is not None:
        assert zimage_size_allowed(ZIMAGE_PROFILE_V7, *result)


@pytest.mark.parametrize(
    ("asked", "swapped"),
    [((576, 1024), (768, 1024)), ((1920, 1080), (1024, 768)), ((900, 900), (1024, 1024))],
)
def test_a_version_with_a_list_swaps_within_the_list(asked, swapped):
    listed = replace(ZIMAGE_PROFILE_V3, geometries=((768, 1024), (1024, 1024), (1024, 768)))
    assert zimage_size_swap(listed, *asked) == swapped


def test_a_tie_in_a_list_goes_to_1024_square_wherever_it_is_listed():
    profile = replace(ZIMAGE_PROFILE_V3, geometries=((512, 512), (1024, 1024)))
    assert zimage_size_swap(profile, 600, 600) == (1024, 1024)
    mirrored = replace(ZIMAGE_PROFILE_V3, geometries=((512, 1024), (1024, 1024)))
    assert zimage_size_swap(mirrored, 724.0773439350246, 1024) == (1024, 1024)  # halfway


@pytest.mark.parametrize(
    "change", [ASKED, {"width": 256, "height": 256}, {"width": "576"}, {"height": "tall"}]
)
def test_validator_still_refuses_an_unprojected_size(change):
    with pytest.raises(ZImageProfileError, match="is not supported"):
        validate_zimage_config(profile_config(**change), profile=ZIMAGE_PROFILE_V7)


def test_an_older_version_still_refuses_with_its_own_message():
    with pytest.raises(ZImageProfileError, match="width 576 conflicts with fixed 1024"):
        validate_zimage_config(profile_config(width=576), profile=ZIMAGE_PROFILE_V3)


def test_a_size_that_is_not_a_number_still_refuses():
    effective = prepare_effective_config(fresh_config(width="wide"))
    assert effective.config["width"] == "wide"
    with pytest.raises(ZImageProfileError):
        validate_zimage_config(effective.config, profile=ZIMAGE_PROFILE_V7)


def test_a_comparison_arm_keeps_the_shared_size():
    prepared = prepare_candidate_baseline(fresh_config(**ASKED))
    assert (prepared["width"], prepared["height"]) == (570, 1010)
    with pytest.raises(ZImageProfileError, match="size 570x1010 is not supported"):
        validate_zimage_config(prepared, profile=ZIMAGE_PROFILE_V7)
