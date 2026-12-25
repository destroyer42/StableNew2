"""IMG-LORA-FAMILIES: one rule decides whether a LoRA belongs to a model, for FLUX.1, Z-Image-Turbo and Klein."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.assets.compatibility import CompatibilityStatus, ModelFamily
from src.image_backends.forge_flux1_profile import (
    FLUX1_DEV_PROFILE_V2,
    FLUX1_DEV_PROFILE_V3,
    FLUX1_SCHNELL_PROFILE_V2,
    FLUX1_SCHNELL_PROFILE_V3,
    flux1_profile_for_variant,
)
from src.image_backends.forge_klein_lora import (
    FLUX1_RULE,
    KLEIN_4B_RULE,
    ZIMAGE_TURBO_RULE,
    classify_lora_fit,
    unavailable_decision,
)
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V6,
    ZIMAGE_BF16_PROFILE_V7,
    ZIMAGE_PROFILE_V7,
    ZIMAGE_PROFILE_V8,
)
from src.image_backends.model_policy import policy_for_profile
from src.image_backends.model_policy_lora import LoraEvidenceContext, assess_lora_selection


def _record(embedded=None, sidecar=None, family=None, status=CompatibilityStatus.UNKNOWN):
    return SimpleNamespace(
        sha256="a" * 64,
        embedded_metadata={"ss_base_model_version": embedded} if embedded else {},
        locations=(SimpleNamespace(sidecar_metadata={"baseModel": sidecar} if sidecar else {}),),
        compatibility=SimpleNamespace(
            status=CompatibilityStatus.RESOLVED if family else status, family=family
        ),
    )


RECORDS = {
    "flux": _record(sidecar="Flux.1 D", family=ModelFamily.FLUX),
    "turbo": _record(embedded="Z-image turbo"),
    "klein": _record(embedded="flux2_klein_4b"),
    "bare_zimage": _record(embedded="zimage"),
    "sdxl": _record(embedded="sdxl_base_v1-0", family=ModelFamily.SDXL),
    "silent": _record(),
}


class _Registry:
    def __init__(self, rule=KLEIN_4B_RULE):
        self.rule = rule

    def for_rule(self, rule):
        return _Registry(rule)

    def __call__(self, name):
        return classify_lora_fit(self.rule, name, RECORDS[name])


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        (
            FLUX1_RULE,
            (
                "compatible",
                "incompatible",
                "incompatible",
                "incompatible",
                "incompatible",
                "unverified",
            ),
        ),
        (
            ZIMAGE_TURBO_RULE,
            (
                "incompatible",
                "compatible",
                "incompatible",
                "unverified",
                "incompatible",
                "unverified",
            ),
        ),
        (
            KLEIN_4B_RULE,
            (
                "incompatible",
                "unverified",
                "compatible",
                "unverified",
                "incompatible",
                "unverified",
            ),
        ),
    ],
)
def test_each_model_takes_only_its_own_loras(rule, expected):
    assert tuple(classify_lora_fit(rule, n, r).status.value for n, r in RECORDS.items()) == expected


@pytest.mark.parametrize(
    "value", ["flux1", "Flux.1 D", "flux-1-dev/lora", "black-forest-labs/FLUX.1-schnell"]
)
def test_the_published_flux1_spellings_fit(value):
    assert classify_lora_fit(FLUX1_RULE, "x", _record(embedded=value)).runnable


def test_a_file_name_alone_neither_admits_nor_refuses():
    hinted = _record(
        family=ModelFamily.SDXL
    )  # resolved from the file name: no metadata field is present
    assert classify_lora_fit(FLUX1_RULE, "x", hinted).status.value == "unverified"


def test_contradicting_metadata_is_never_runnable():
    mixed = _record(embedded="flux1", sidecar="SDXL 1.0", status=CompatibilityStatus.CONFLICTING)
    assert classify_lora_fit(FLUX1_RULE, "x", mixed).status.value == "conflicting"


def test_an_unknown_file_says_how_to_fix_it():
    reason = classify_lora_fit(ZIMAGE_TURBO_RULE, "x", RECORDS["silent"]).reason
    assert '"baseModel": "Z-Image-Turbo"' in reason


@pytest.mark.parametrize("profile", [FLUX1_DEV_PROFILE_V3, FLUX1_SCHNELL_PROFILE_V3])
def test_flux1_v3_admits_up_to_three(profile):
    policy, context = policy_for_profile(profile), LoraEvidenceContext(_Registry())
    assert not assess_lora_selection(policy, [("flux", 0.8)] * 3, context).blocked
    assert assess_lora_selection(policy, [("flux", 0.8)] * 4, context).over_limit
    assert assess_lora_selection(policy, [("silent", 0.8)], context).blocked
    assert flux1_profile_for_variant((profile.transformer_variant, False)) is profile


@pytest.mark.parametrize("profile", [ZIMAGE_PROFILE_V8, ZIMAGE_BF16_PROFILE_V7])
def test_zimage_admits_its_pins_and_named_loras(profile):
    policy, pin = policy_for_profile(profile), profile.loras[0].logical_name
    result = assess_lora_selection(
        policy, [(pin, 0.6), ("turbo", 0.6)], LoraEvidenceContext(_Registry())
    )
    assert not result.blocked and set(result.statuses.values()) == {"compatible"}
    assert assess_lora_selection(policy, [("sdxl", 0.6)], _Registry()).statuses == {
        "sdxl": "incompatible"
    }


@pytest.mark.parametrize(
    "profile",
    [FLUX1_DEV_PROFILE_V2, FLUX1_SCHNELL_PROFILE_V2, ZIMAGE_PROFILE_V7, ZIMAGE_BF16_PROFILE_V6],
)
def test_published_versions_keep_refusing(profile):
    policy = policy_for_profile(profile)
    assert all(
        assess_lora_selection(policy, [(n, 0.6)], _Registry()).blocked for n in ("flux", "turbo")
    )


def test_a_resolver_that_only_knows_klein_never_admits_another_model():
    def klein_only(name):
        return unavailable_decision(name, "unused")

    assert assess_lora_selection(
        policy_for_profile(FLUX1_DEV_PROFILE_V3), [("flux", 1.0)], klein_only
    ).blocked
