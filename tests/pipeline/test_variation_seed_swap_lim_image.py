"""LIM-IMAGE item 2: a variation seed left on by another model no longer refuses a Qwen-Image, Ideogram 4 or ComfyUI SDXL job.

Qwen-Image draws the variation seed itself (VARIATION-SEED-REST) and loses only a seed resize. For the others it is switched off with a ``profile_value_normalized`` record and a Preview notice, as Z-Image does (ZIMAGE-SUBSEED,
``test_zimage_seed_variation_dropped.py``). A frozen job and a Model Comparison arm still refuse the value, Forge keeps
its variation seeds, and the swap changes only what was asked for.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.gui_v2.adaptation_notice import (
    compact_adaptation_notice,
    manifest_from_effective_configuration,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_21_PROFILE_V1 as QWEN,
)
from src.image_backends.comfy_qwen_image_profile import (
    QwenImageProfileError,
    validate_qwen_image_config,
)
from src.image_backends.comfy_sdxl_profile import validate_sdxl_comfy_config
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_V1 as IDEOGRAM
from src.image_backends.diffusers_ideogram4_profile import (
    Ideogram4ProfileError,
    validate_ideogram4_config,
)
from src.image_backends.model_policy import (
    RegistryFamilyLookup,
    apply_model_compile_policy,
    drop_unsupported_seed_variation,
    prepare_candidate_baseline,
)
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from src.pipeline.job_models_v2 import (
    ImageWorkloadSpec,
    NJRProvenance,
    OutputPlan,
    SourceDescriptor,
    SourceKind,
    StageConfig,
    WorkloadKind,
)
from src.pipeline.njr_compiler import (
    NjrDraft,
    PolicyState,
    RawImagePlan,
    compile_njr,
    prepare_image_config,
)

SDXL = "juggernautXL_v9.safetensors"
SD15 = "v1-5-pruned-emaonly.safetensors"
VARIATION = {
    "subseed": 77,
    "subseed_strength": 0.5,
    "seed_resize_from_h": 512,
    "seed_resize_from_w": 768,
}
#: Qwen-Image names the seed resize it does not draw; Ideogram 4 refuses the whole variation.
REFUSED = "variation seeds|seed_resize_from_h is unsupported"
COMFY = {"image": {"backend_id": "comfyui"}}
FORGE = {"image": {"backend_id": "forge_webui"}}


def _qwen(**extra: Any) -> dict[str, Any]:
    return {
        "model": QWEN.model_name,
        "prompt": "A lighthouse at dusk",
        "seed": 42,
        "txt2img": {"model": QWEN.model_name, "width": 1264, "height": 848, **VARIATION},
        **extra,
    }


def _ideogram(**extra: Any) -> dict[str, Any]:
    return {
        "model": IDEOGRAM.model_name,
        "prompt": "A ceramic teapot",
        "seed": 42,
        "steps": 20,
        "width": 1024,
        "height": 1024,
        "prompt_optimizer": {"enabled": False},
        **VARIATION,
        **extra,
    }


def _sdxl_comfy(backend_options: Any = COMFY, **extra: Any) -> dict[str, Any]:
    return {
        "model": SDXL,
        "prompt": "a castle",
        "seed": 5,
        "backend_options": copy.deepcopy(backend_options),
        "txt2img": {"model": SDXL, "steps": 24, "width": 1024, "height": 1024, **VARIATION},
        **extra,
    }


def _sd15_comfy() -> dict[str, Any]:
    config = _sdxl_comfy(model=SD15)
    config["txt2img"]["model"] = SD15
    return config


@pytest.fixture(autouse=True)
def _classified(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registry's answer for the two checkpoints (CI has no scanned model folders)."""

    families = {SDXL: ModelFamily.SDXL, SD15: ModelFamily.SD1}

    def lookup(_self: Any, name: str) -> Any:
        if name not in families:
            return None
        return CompatibilityProfile(CompatibilityStatus.RESOLVED, families[name], ())

    monkeypatch.setattr(RegistryFamilyLookup, "__call__", lookup)


def _variation_of(config: dict[str, Any]) -> dict[str, Any]:
    """The variation settings wherever a configuration states them (top level and the txt2img stage)."""

    return {
        (name, key): section[key]
        for name, section in (("config", config), ("txt2img", config.get("txt2img") or {}))
        for key in VARIATION
        if key in section
    }


RESIZE = {"seed_resize_from_h", "seed_resize_from_w"}
#: What each family switches off.
DROPPED = {"qwen": RESIZE, "ideogram": set(VARIATION), "sd15_comfy": set(VARIATION)}
FAMILIES = {
    "qwen": lambda: _qwen(),
    "ideogram": lambda: _ideogram(),
    "sd15_comfy": lambda: _sd15_comfy(),
}


@pytest.mark.parametrize("family", FAMILIES)
def test_a_draft_with_variation_compiles_and_is_noticed(family: str) -> None:
    config = FAMILIES[family]()

    prepared, evidence = prepare_image_config(copy.deepcopy(config))

    kept = {key for (_name, key), value in _variation_of(prepared).items() if value not in (-1, 0)}
    assert kept == set(VARIATION) - DROPPED[family]
    assert evidence is not None
    changed = {item["setting"]: item for item in evidence["normalized"]}
    assert changed["seed_resize_from_h"] == {"setting": "seed_resize_from_h", "from": 512, "to": -1}
    if family != "qwen":
        assert changed["subseed_strength"] == {
            "setting": "subseed_strength",
            "from": 0.5,
            "to": 0.0,
        }
        assert changed["subseed"] == {"setting": "subseed", "from": 77, "to": -1}
    assert set(changed) == DROPPED[family]
    notice = compact_adaptation_notice(manifest_from_effective_configuration(evidence))
    assert "seed_resize_from_h" in notice  # the operator is told in Preview
    assert prepared["seed"] == config["seed"]  # the main seed is theirs


def test_a_swapped_draft_passes_each_familys_own_validator() -> None:
    prepare_image_config(
        _qwen()
    )  # apply_qwen_image_compile_policy ran inside and validated the result
    prepare_image_config(_ideogram())
    prepared, _evidence = prepare_image_config(_sdxl_comfy())
    # The ComfyUI SDXL admission rule returns nothing and raises on a refusal.
    assert validate_sdxl_comfy_config(prepared) is None
    assert (
        validate_sdxl_comfy_config(prepared["txt2img"] | {"txt2img": prepared["txt2img"]}) is None
    )


@pytest.mark.parametrize("family", FAMILIES)
def test_settings_that_are_already_off_are_not_reported(family: str) -> None:
    config = FAMILIES[family]()
    for section in (config, config["txt2img"]) if "txt2img" in config else (config,):
        for key, off in (
            ("subseed", -1),
            ("subseed_strength", 0.0),
            ("seed_resize_from_h", -1),
            ("seed_resize_from_w", 0),
        ):
            if key in section:
                section[key] = off
    assert prepare_effective_config(config).normalizations == ()
    assert prepare_image_config(config)[1] is None


def test_the_swap_runs_through_the_real_compile_of_a_raw_draft() -> None:
    config = _qwen()
    config["backend_options"] = {"image": {"backend_id": "comfyui"}}
    draft = NjrDraft(
        job_id="job-qwen",
        workload_kind=WorkloadKind.IMAGE,
        source=SourceDescriptor(kind=SourceKind.CLI, display_name="unit"),
        workload=ImageWorkloadSpec(
            positive_prompt="A lighthouse at dusk", negative_prompt="", config=config
        ),
        stages=(StageConfig(stage_type="txt2img", enabled=True),),
        output_plan=OutputPlan(),
        provenance=NJRProvenance(seed=42, metadata={}),
        policy_state=PolicyState.RAW,
        raw_plan=RawImagePlan(
            stages_for=lambda _c, _a: (
                StageConfig(stage_type="txt2img", enabled=True, model=QWEN.model_name),
            ),
            model_name_for=lambda c: c["txt2img"]["model"],
        ),
    )

    record = compile_njr(draft)

    assert record.config["txt2img"]["subseed_strength"] == 0.5
    assert record.config["txt2img"]["subseed"] == 77
    assert record.config["txt2img"]["seed_resize_from_h"] == -1
    evidence = record.provenance.metadata["effective_configuration"]
    assert {item["setting"] for item in evidence["normalized"]} == RESIZE
    assert record.backend_options["image"]["model_profile"] == {
        "id": QWEN.profile_id,
        "version": 3,  # fresh work freezes the latest version
    }


def test_forge_and_a1111_keep_their_variation_seeds() -> None:
    for options in (FORGE, {"image": {"backend_id": "a1111_webui"}}):
        config = _sdxl_comfy(options)
        before = copy.deepcopy(config)
        prepared, evidence = prepare_image_config(config)
        assert prepared == before and evidence is None


def test_a_checkpoint_without_a_backend_follows_the_configured_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _sdxl_comfy(None)
    config.pop("backend_options")
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )
    assert prepare_effective_config(copy.deepcopy(config)).normalizations == ()
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "comfyui"
    )
    assert prepare_effective_config(copy.deepcopy(config)).normalizations == ()  # SDXL can
    assert {c["setting"] for c in prepare_effective_config(_sd15_comfy()).normalizations} == set(
        VARIATION
    )


def test_sdxl_on_comfy_keeps_its_variation_seeds_without_a_notice() -> None:
    config = _sdxl_comfy()
    before = copy.deepcopy(config)
    prepared, evidence = prepare_image_config(config)
    assert prepared == before and evidence is None
    validate_sdxl_comfy_config({"txt2img": prepared["txt2img"]})


@pytest.mark.parametrize("family", ["qwen", "ideogram"])
def test_a_frozen_job_still_refuses_the_value(family: str) -> None:
    config = FAMILIES[family]()
    stage = config["txt2img"] if "txt2img" in config else config
    with pytest.raises((QwenImageProfileError, Ideogram4ProfileError), match=REFUSED):
        if family == "qwen":
            validate_qwen_image_config(QWEN, {"model": QWEN.model_name, "txt2img": stage})
        else:
            validate_ideogram4_config(config)


def test_apply_model_compile_policy_itself_still_refuses_it() -> None:
    """The swap belongs to the fresh-run preparation; the compile policy every other caller uses is unchanged."""

    with pytest.raises(QwenImageProfileError, match=REFUSED):
        apply_model_compile_policy(_qwen())
    with pytest.raises(Ideogram4ProfileError, match=REFUSED):
        apply_model_compile_policy(_ideogram())


@pytest.mark.parametrize("family", FAMILIES)
def test_a_model_comparison_arm_keeps_the_study_seed_request(family: str) -> None:
    config = FAMILIES[family]()
    before = copy.deepcopy(config)
    prepare_candidate_baseline(config)
    assert _variation_of(config) == _variation_of(
        before
    )  # nothing was changed to force an arm through
    if family != "sd15_comfy":
        with pytest.raises((QwenImageProfileError, Ideogram4ProfileError), match=REFUSED):
            apply_model_compile_policy(config)


def test_the_swap_changes_only_the_variation_settings() -> None:
    config = _qwen(seed=9)
    config["txt2img"]["width"] = 848
    config["txt2img"]["height"] = 1264
    swapped = copy.deepcopy(config)
    drop_unsupported_seed_variation(swapped)
    for section, original in ((swapped, config), (swapped["txt2img"], config["txt2img"])):
        for key, value in original.items():
            if key not in VARIATION and key != "txt2img":
                assert section[key] == value


def test_a_promptpack_with_variation_compiles_for_qwen_and_records_the_swap(tmp_path) -> None:
    """The PromptPack compiler runs the same swap before its model policy, and its Preview manifest carries it."""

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
        "txt2img": {
            "model": QWEN.model_name,
            "steps": 30,
            "width": 1264,
            "height": 848,
            **VARIATION,
        },
        "backend_options": {"image": {"backend_id": "comfyui"}},
        "prompt_optimizer": {"enabled": False},
        "pipeline": {"images_per_prompt": 1, "loop_count": 1},
        "randomization": {"enabled": False},
    }
    path = _write_native_pack(manager.packs_dir / "qwen.json", text="A lighthouse at dusk.")
    builder = PromptPackNormalizedJobBuilder(
        config_manager=manager,
        job_builder=JobBuilderV2(time_fn=lambda: 1, id_fn=SequentialIdGenerator()),
        packs_dir=manager.packs_dir,
    )
    entry = PackJobEntry(
        pack_id=path.name,
        pack_name="Qwen",
        stage_flags={"txt2img": True},
        randomizer_metadata={"enabled": False},
        config_snapshot={},
        pack_row_index=0,
    )

    (record,) = builder.build_jobs([entry])

    assert record.config["subseed"] == 77 and record.config["subseed_strength"] == 0.5
    manifest = record.provenance.metadata["prompt_adaptation"]
    changed = {
        op["details"]["setting"]: op["details"]
        for op in manifest["operations"]
        if op["code"] == "profile_value_normalized"
    }
    assert changed["seed_resize_from_h"] == {"setting": "seed_resize_from_h", "from": 512, "to": -1}
    assert not {"subseed", "subseed_strength"} & set(changed)
    assert "seed_resize_from_h" in compact_adaptation_notice(manifest)
