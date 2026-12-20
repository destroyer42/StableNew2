"""Z9: full precision v5 is v4 plus exactly the FP8 line's LoRA slot; stored full precision v1 to v4 admit none."""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.image_backends.exact_model_profile import (
    model_profile_for_model,
    profile_prompt_refusal,
    validate_profile_njr,
)
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V1,
    ZIMAGE_BF16_PROFILE_V2,
    ZIMAGE_BF16_PROFILE_V3,
    ZIMAGE_BF16_PROFILE_V4,
    ZIMAGE_BF16_PROFILE_V5,
    ZIMAGE_BF16_PROFILE_V7,
    ZIMAGE_PROFILE_V3,
    ZIMAGE_PROFILE_V6,
    ZImageProfileError,
    latest_zimage_profile,
    validate_zimage_config,
    validate_zimage_njr,
    zimage_profile_for_reference,
)
from src.image_backends.model_policy import resolve_model_policy
from src.image_backends.model_policy_lora import assess_lora_selection
from src.pipeline.cli_njr_builder import build_cli_njr

FULL = ZIMAGE_BF16_PROFILE_V7  # what fresh work freezes
MODEL = FULL.transformer.filename
FIRST, SECOND = (asset.logical_name for asset in FULL.loras)
BASE = "a ceramic teapot on a table"
OLD = (
    ZIMAGE_BF16_PROFILE_V1,
    ZIMAGE_BF16_PROFILE_V2,
    ZIMAGE_BF16_PROFILE_V3,
    ZIMAGE_BF16_PROFILE_V4,
)


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def tag(name: str, strength: float) -> str:
    return f"<lora:{name}:{strength:g}>"


def record(prompt: str, *, profile=None):
    config = {"txt2img": {"model": MODEL, "seed": 5}}
    if profile:
        config["backend_options"] = {
            "image": {"backend_id": "forge_webui", "model_profile": profile.reference()}
        }
    return build_cli_njr(prompt=prompt, config=config, batch_size=1)


def test_v5_is_v4_plus_the_fp8_lines_lora_rules_and_nothing_else():
    assert ZIMAGE_BF16_PROFILE_V5.reference() == {"id": "z_image_turbo_bf16", "version": 5}
    assert (
        latest_zimage_profile(MODEL) is FULL and model_profile_for_model(MODEL) == FULL.reference()
    )
    assert (
        replace(
            ZIMAGE_BF16_PROFILE_V5,
            version=4,
            max_loras=0,
            loras=(),
            qualification_status=ZIMAGE_BF16_PROFILE_V4.qualification_status,
        )
        == ZIMAGE_BF16_PROFILE_V4
    )
    rules = ("max_loras", "loras", "lora_strength_range", "lora_combined_strength_max")
    for fp8 in (ZIMAGE_PROFILE_V3, ZIMAGE_PROFILE_V6):
        assert [getattr(FULL, name) for name in rules] == [getattr(fp8, name) for name in rules]
    assert (FULL.max_loras, FULL.lora_strength_range, FULL.lora_combined_strength_max) == (
        2,
        (0.4, 1.0),
        1.4,
    )
    assert FULL.qualification_status == "not_gpu_qualified; lora_not_gpu_qualified"


def test_the_older_versions_are_unchanged_and_still_resolve():
    for old in OLD:
        assert (old.max_loras, old.loras) == (0, ())
        assert old.qualification_status == "not_gpu_qualified"
        assert zimage_profile_for_reference(old.reference()) is old
    assert ZIMAGE_PROFILE_V6.qualification_status.startswith("one_generation_observed")


@pytest.mark.parametrize(
    "tags",
    [
        [(FIRST, 0.4)],
        [(SECOND, 1.0)],
        [(FIRST, 0.8)],
        [(SECOND, 0.8)],
        [(FIRST, 0.7), (SECOND, 0.7)],
        [(FIRST, 0.8), (SECOND, 0.6)],
    ],
)
def test_pinned_loras_within_bounds_compile_and_pass_admission(tags):
    prompt = " ".join([BASE, *(tag(*item) for item in tags)])
    job = record(prompt)
    assert job.backend_options["image"]["model_profile"] == FULL.reference()
    assert job.positive_prompt == prompt
    validate_zimage_njr(job)


@pytest.mark.parametrize(
    "extra,reason",
    [
        (f"{tag(FIRST, 0.4)} {tag(FIRST, 0.4)}", "requested more than once"),
        (f"{tag(FIRST, 0.4)} {tag(SECOND, 0.4)} {tag('c', 0.4)}", "admits at most 2"),
        (tag(FIRST, 0.3), "outside 0.4 to 1"),
        (tag(SECOND, 1.1), "outside 0.4 to 1"),
        (f"{tag(FIRST, 0.8)} {tag(SECOND, 0.8)}", "add up to 1.6, over the combined limit of 1.4"),
    ],
    ids=["repeated", "third", "low", "high", "combined"],
)
def test_v5_refuses_what_the_fp8_line_refuses(extra, reason):
    with pytest.raises(ZImageProfileError, match=reason):
        validate_zimage_config({}, prompt=f"{BASE} {extra}", profile=FULL)
    with pytest.raises(ZImageProfileError, match=reason):
        validate_zimage_njr(record(f"{BASE} {extra}"))


@pytest.mark.parametrize("profile", OLD, ids=[f"v{p.version}" for p in OLD])
def test_stored_older_versions_keep_refusing_a_lora(profile):
    prompt = f"{BASE} {tag(FIRST, 0.8)}"
    with pytest.raises(ZImageProfileError, match="adapter/embedding tokens"):
        validate_zimage_config({}, prompt=prompt, profile=profile)
    with pytest.raises(ZImageProfileError):
        validate_zimage_njr(record(prompt, profile=profile))


def test_the_policy_offers_the_two_loras_and_says_the_slot_is_not_gpu_run():
    policy = resolve_model_policy(MODEL)
    assert policy.profile_ref == FULL.reference() and policy.feature("lora").limit == 2
    assert not assess_lora_selection(policy, [(FIRST, 0.7), (SECOND, 0.7)], None).blocked
    assert assess_lora_selection(policy, [("adapter", 0.8)], None).blocked
    assert "No GPU qualification of this file yet. Its LoRA slot has not been run" in policy.note
    assert "Its LoRA slot" not in resolve_model_policy(ZIMAGE_PROFILE_V6.transformer.filename).note


def test_a_typed_lora_that_names_no_model_is_refused_before_the_job_is_queued():
    text = f"{BASE} {tag('adapter', 0.8)}"
    reason = "LoRA 'adapter' is not verified for Z-Image-Turbo"
    assert reason in (profile_prompt_refusal(FULL, text) or "")
    with pytest.raises(ZImageProfileError, match=reason):
        validate_profile_njr(record(text))
    assert profile_prompt_refusal(ZIMAGE_BF16_PROFILE_V5, text).startswith(
        "Z-Image"
    )  # v5 keeps its own pin refusal
