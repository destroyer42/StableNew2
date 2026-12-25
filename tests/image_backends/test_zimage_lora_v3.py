"""ZIMAGE-LORA: Z-Image-Turbo FP8 profile v3 admits one or two pinned LoRAs; v1 and v2 admit none."""

from __future__ import annotations

import hashlib
import os
from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.assets.resource_catalog import load_catalog
from src.assets.resource_readiness import InstalledEvidence, InstalledFile, build_report
from src.image_backends.exact_model_profile import profile_prompt_refusal, validate_profile_njr
from src.image_backends.forge_klein_assets import KleinProfileError, verify_zimage_loras
from src.image_backends.forge_klein_profile import KleinAsset
from src.image_backends.forge_zimage_lora import spell_zimage_loras
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V1,
    ZIMAGE_BF16_PROFILE_V4,
    ZIMAGE_PROFILE_V1,
    ZIMAGE_PROFILE_V2,
    ZIMAGE_PROFILE_V3,
    ZIMAGE_PROFILE_V4,
    ZIMAGE_PROFILE_V8,
    ZImageProfileError,
    latest_zimage_profile,
    project_zimage_wire_payload,
    validate_zimage_config,
    validate_zimage_njr,
)
from src.image_backends.model_policy import policy_for_profile, resolve_model_policy
from src.image_backends.model_policy_lora import assess_lora_selection
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.njr_core_v26 import LoRATag
from src.prompting.prompt_adaptation import (
    LoraContribution,
    StructuredPromptInput,
    adapt_structured_prompt,
)

MODEL = ZIMAGE_PROFILE_V3.transformer.filename
FIRST, SECOND = (asset.logical_name for asset in ZIMAGE_PROFILE_V3.loras)
BASE = "a ceramic teapot on a table"


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def tag(name: str = FIRST, strength: float = 0.8) -> str:
    return f"<lora:{name}:{strength:g}>"


def record(prompt: str, *, profile=None, adetailer: bool = False):
    config = {
        "txt2img": {"model": MODEL, "seed": 5},
        "pipeline": {"adetailer_enabled": adetailer},
        **(
            {"adetailer": {"enabled": True, "adetailer_model": "face_yolov8n.pt"}}
            if adetailer
            else {}
        ),
        **(
            {
                "backend_options": {
                    "image": {"backend_id": "forge_webui", "model_profile": profile.reference()}
                }
            }
            if profile
            else {}
        ),
    }
    return build_cli_njr(prompt=prompt, config=config, batch_size=1)


def test_v3_is_v2_plus_two_pinned_slots_and_older_versions_are_unchanged():
    assert (
        latest_zimage_profile(MODEL) is ZIMAGE_PROFILE_V8
    )  # v3 with the size range, upscale and masks
    assert replace(ZIMAGE_PROFILE_V4, version=3, size_range=None) == ZIMAGE_PROFILE_V3
    assert ZIMAGE_PROFILE_V3.reference() == {"id": "z_image_turbo_fp8_scaled", "version": 3}
    unchanged = replace(
        ZIMAGE_PROFILE_V3,
        version=2,
        max_loras=0,
        loras=(),
        qualification_status=ZIMAGE_PROFILE_V2.qualification_status,
    )
    assert unchanged == ZIMAGE_PROFILE_V2
    for old in (ZIMAGE_PROFILE_V1, ZIMAGE_PROFILE_V2, ZIMAGE_BF16_PROFILE_V1):
        assert (old.max_loras, old.loras) == (0, ())
    limits = ZIMAGE_PROFILE_V3.max_loras, ZIMAGE_PROFILE_V3.lora_strength_range
    assert limits == (2, (0.4, 1.0)) and ZIMAGE_PROFILE_V3.lora_combined_strength_max == 1.4


def test_the_profile_pins_are_exactly_the_catalog_pins():
    catalog = {
        (v.suggested_filename, v.sha256, v.size_bytes)
        for resource in load_catalog().resources
        if resource.capability.id == "image.zimage_lora"
        for spec in resource.files
        for v in spec.variants
    }
    assert catalog == {(a.filename, a.sha256, a.size) for a in ZIMAGE_PROFILE_V3.loras}


def test_an_installed_pinned_lora_reports_ready_for_use():
    files = tuple(
        InstalledFile("lora", a.filename, a.size, a.sha256) for a in ZIMAGE_PROFILE_V3.loras
    )
    report = build_report(load_catalog(), InstalledEvidence(files, "refresh", True))
    entries = [e for e in report["resources"] if e["category"] == "image_lora"]
    assert [(e["status"], e["ready_for_use"]) for e in entries] == [("verified", True)] * 2


@pytest.mark.parametrize("name", [FIRST, SECOND])
@pytest.mark.parametrize("strength", [0.4, 0.8, 1.0])
def test_one_pinned_lora_within_bounds_compiles_and_passes_admission(name, strength):
    job = record(f"{BASE} {tag(name, strength)}")
    assert job.backend_options["image"]["model_profile"] == ZIMAGE_PROFILE_V8.reference()
    assert tag(name, strength) in job.positive_prompt
    validate_zimage_njr(job)


@pytest.mark.parametrize(
    "extra,reason",
    [
        (tag("adapter"), "LoRA 'adapter' is not verified for Z-Image-Turbo"),
        (f"{tag()} {tag(SECOND)}", "add up to 1.6, over the combined limit of 1.4"),
        (f"{tag()} {tag(SECOND, 0.61)}", "add up to 1.41"),
        (f"{tag()} {tag(strength=0.4)}", "more than once"),
        (f"{tag(strength=0.4)} {tag(SECOND, 0.4)} {tag('adapter', 0.4)}", "3 LoRAs are requested"),
        (tag(strength=0.39), "strength 0.39 is outside 0.4 to 1"),
        (tag(strength=1.01), "strength 1.01 is outside 0.4 to 1"),
        (f"<lora:{FIRST}>", "adapter/embedding tokens"),
        (f"<lora:{FIRST}:0.8:0.8>", "adapter/embedding tokens"),
        (f"<lora:{FIRST}:-0.8>", "strength -0.8 is outside 0.4 to 1"),
        (f"<lyco:{FIRST}:0.8>", "adapter/embedding tokens"),
        (f"{tag()} <LoRA:{FIRST.lower()}:0.4>", "more than once"),
        (f"{tag()} embedding:token", "adapter/embedding tokens"),
    ],
)
def test_anything_else_is_refused_with_a_reason_and_nothing_is_dropped_or_clamped(extra, reason):
    with pytest.raises(ZImageProfileError, match=reason):
        validate_profile_njr(record(f"{BASE} {extra}"))


ODD_SPELLINGS = [
    (tag(FIRST.lower()), "must be written exactly as"),
    (tag(FIRST.upper()), "must be written exactly as"),
    (f"<LoRA:{FIRST}:0.8>", f"LoRA '{FIRST}' must be written exactly as <lora:{FIRST}:0.8>"),
    (f"< lora: {FIRST} :0.8>", f"LoRA '{FIRST}' must be written exactly as <lora:{FIRST}:0.8>"),
    (f"<lora: {FIRST}:0.8>", f"LoRA '{FIRST}' must be written without spaces"),
]


@pytest.mark.parametrize("odd,reason", ODD_SPELLINGS)
def test_other_capitals_and_spaces_become_the_exact_name_and_a_frozen_prompt_is_judged_as_written(
    odd, reason
):
    """Forge finds a LoRA only by its exact file name, so the job itself carries that name (as SDXL's match allows)."""

    job = record(f"{BASE} {odd}")
    assert job.positive_prompt == f"{BASE} {tag()}"
    validate_profile_njr(job)
    assert profile_prompt_refusal(ZIMAGE_PROFILE_V8, f"{BASE} {odd}") is None

    frozen = replace(job, workload=replace(job.workload, positive_prompt=f"{BASE} {odd}"))
    with pytest.raises(ZImageProfileError, match=reason):
        validate_profile_njr(frozen)


def test_a_lora_from_the_saved_list_gets_its_file_name_and_an_unknown_one_keeps_its_own():
    files = {"my style": "My Style"}

    def spelled(text: str) -> str:
        return spell_zimage_loras(ZIMAGE_PROFILE_V8, text, lambda name: files.get(name.lower()))

    assert spelled("a < LoRA: my style :0.5> b") == "a <lora:My Style:0.5> b"
    assert spelled("a <lora:Other:0.5> <lora:My Style>") == "a <lora:Other:0.5> <lora:My Style>"
    assert spell_zimage_loras(ZIMAGE_PROFILE_V2, "a <LoRA:x:1>") == "a <LoRA:x:1>"  # takes none


def test_the_lora_list_of_a_pack_is_judged_by_the_same_match():
    policy = policy_for_profile(ZIMAGE_PROFILE_V8)
    odd = f" {FIRST.lower()}"
    found = assess_lora_selection(policy, [(odd, 0.8)], None)
    assert not found.problems and found.statuses == {odd: "compatible"}


@pytest.mark.parametrize(
    "pair", [(0.8, 0.6), (1.0, 0.4), (0.4, 1.0)], ids=["planned", "high-low", "low-high"]
)
def test_two_pinned_loras_within_each_and_the_combined_limit_pass_admission(pair):
    prompt = f"{BASE} {tag(FIRST, pair[0])} {tag(SECOND, pair[1])}"
    job = record(prompt)
    assert (
        tag(FIRST, pair[0]) in job.positive_prompt and tag(SECOND, pair[1]) in job.positive_prompt
    )
    validate_zimage_njr(job)


def test_each_of_two_loras_is_held_to_the_bounds():
    with pytest.raises(ZImageProfileError, match="strength 0.3 is outside"):
        validate_zimage_njr(record(f"{BASE} {tag(FIRST, 0.8)} {tag(SECOND, 0.3)}"))


def test_a_prompt_that_is_only_the_tag_is_refused():
    with pytest.raises(ZImageProfileError, match="natural-language"):
        validate_zimage_njr(record(tag()))


def test_strength_overrides_and_other_locked_values_stay_refused():
    for config in ({"lora_strengths": [{"name": FIRST, "strength": 0.8}]}, {"shift": 3}):
        with pytest.raises(ZImageProfileError):
            validate_zimage_config(config, prompt=f"{BASE} {tag()}", profile=ZIMAGE_PROFILE_V3)


@pytest.mark.parametrize("profile", [ZIMAGE_PROFILE_V1, ZIMAGE_PROFILE_V2], ids=["v1", "v2"])
def test_v1_and_v2_keep_refusing_loras(profile):
    with pytest.raises(ZImageProfileError, match="adapter/embedding tokens"):
        validate_zimage_config({}, prompt=f"{BASE} {tag()}", profile=profile)
    with pytest.raises(ZImageProfileError, match="adapter/embedding tokens"):
        validate_zimage_njr(record(f"{BASE} {tag()}", profile=profile))


def test_the_full_weights_file_has_no_lora_slot():
    with pytest.raises(ZImageProfileError, match="adapter/embedding tokens"):
        validate_zimage_config({}, prompt=f"{BASE} {tag()}", profile=ZIMAGE_BF16_PROFILE_V1)


def test_a_declared_lora_that_is_not_in_the_prompt_is_refused():
    job = record(BASE)
    declared = replace(job, provenance=replace(job.provenance, lora_tags=(LoRATag(FIRST, 0.8),)))
    with pytest.raises(ZImageProfileError, match="not in the prompt"):
        validate_zimage_njr(declared)


def test_the_wire_payload_keeps_the_tag_and_the_locked_recipe():
    prompt = f"{BASE} {tag(SECOND, 0.6)}"
    config = {
        "model": MODEL,
        "backend_options": {
            "image": {"backend_id": "forge_webui", "model_profile": ZIMAGE_PROFILE_V3.reference()}
        },
    }
    payload = {
        "prompt": prompt,
        "negative_prompt": "",
        "seed": 5,
        "steps": 9,
        "sampler_name": "Euler",
        "scheduler": "Beta",
        "cfg_scale": 1.0,
        "width": 1024,
        "height": 1024,
        "batch_size": 1,
        "n_iter": 1,
    }
    assert project_zimage_wire_payload(config, dict(payload), prompt=prompt) == {
        **payload,
        "distilled_cfg_scale": 9.0,
        "send_images": True,
        "save_images": False,
    }
    with pytest.raises(ZImageProfileError, match="prompt changed"):
        project_zimage_wire_payload(config, {**payload, "prompt": BASE}, prompt=prompt)


def _tiny_profile(tmp_path):
    path = tmp_path / "tiny.safetensors"
    path.write_bytes(b"pinned-bytes")
    asset = KleinAsset(
        "lora", path.name, 12, hashlib.sha256(b"pinned-bytes").hexdigest(), "Lora", "", ""
    )
    return replace(ZIMAGE_PROFILE_V3, loras=(asset,)), path


def _client(*entries):
    return SimpleNamespace(get_loras=lambda: list(entries))


def test_forge_must_serve_the_pinned_bytes_under_that_name(tmp_path):
    profile, path = _tiny_profile(tmp_path)
    entry = {"name": "tiny", "alias": "other", "path": str(path)}
    assert verify_zimage_loras(profile, ("tiny",), client=_client(entry))["tiny"]["verified"]
    with pytest.raises(KleinProfileError, match="it lists 0"):
        verify_zimage_loras(profile, ("tiny",), client=_client())
    shadow = {"name": "x", "alias": "tiny", "path": str(tmp_path / "x.safetensors")}
    with pytest.raises(KleinProfileError, match="it lists 2"):
        verify_zimage_loras(profile, ("tiny",), client=_client(entry, shadow))
    with pytest.raises(KleinProfileError, match="not tiny.safetensors"):
        verify_zimage_loras(
            profile, ("tiny",), client=_client({"name": "tiny", "path": shadow["path"]})
        )
    before = path.stat()
    path.write_bytes(b"other--bytes")
    # A verified file is remembered by size and file times. A same-size rewrite within one clock tick can leave both
    # as they were, so the change is stamped here: the check is that a change that shows is hashed again.
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
    with pytest.raises(KleinProfileError, match="SHA-256"):
        verify_zimage_loras(profile, ("tiny",), client=_client(entry))


def test_the_policy_states_two_loras_and_assesses_it_by_the_pins():
    policy = resolve_model_policy(MODEL)
    assert policy.feature("lora").limit == 2
    assert not policy_for_profile(ZIMAGE_BF16_PROFILE_V4).feature("lora").supported
    ok = assess_lora_selection(policy, [(FIRST, 0.8)], None)
    assert not ok.blocked and ok.statuses == {FIRST: "compatible"}
    assert not assess_lora_selection(policy, [(FIRST, 0.8), (SECOND, 0.6)], None).blocked
    for selection in ([("adapter", 0.8)], [(FIRST, 0.8), (SECOND, 0.8)], [(FIRST, 1.5)]):
        assert assess_lora_selection(policy, selection, None).blocked


@pytest.mark.parametrize(
    "loras,kept",
    [
        ([(FIRST, 0.8)], [FIRST]),
        ([(FIRST, 0.8), (SECOND, 0.8)], [FIRST, SECOND]),  # not trimmed: admission refuses two
        ([(FIRST, 1.5)], [FIRST]),  # not dropped or clamped: admission refuses the strength
        (
            [("adapter", 0.8), (FIRST, 0.8)],
            [FIRST],
        ),  # another model's adapter is omitted, on record
    ],
)
def test_pack_adaptation_never_trims_or_clamps_a_pinned_lora(loras, kept):
    adapted = adapt_structured_prompt(
        resolve_model_policy(MODEL),
        StructuredPromptInput(
            positive_prose=(BASE,),
            loras=tuple(LoraContribution(name, weight, "pack") for name, weight in loras),
        ),
    )
    assert [(item.name, item.weight) for item in adapted.loras] == [
        (name, dict(loras)[name]) for name in kept
    ]
    dropped = [op.code for op in adapted.plan.operations if op.code.startswith("lora_dropped")]
    assert dropped == ["lora_dropped_unverified"] * (len(loras) - len(kept))
