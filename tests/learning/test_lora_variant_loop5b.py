"""LEARN-LOOP LOOP-5b: LoRA strength as a phone Learning test variable.

A phone LoRA test is a LoRA Composition Add / Remove experiment on the picture's own LoRA. Hermetic, on the rig of
``test_phone_experiment_p6``: the real ``compile_qualification_state`` freeze, a real ``QualificationBatchService`` over
a real ``JobService`` and a temp repository, and a fake registry resolver for the LoRA's identity. No backend or GPU.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.learning import lora_composition as lc
from src.learning import lora_variant
from src.learning import phone_experiment as phone
from src.learning.experiment_execution import thaw_snapshot
from tests.learning import test_phone_experiment_p6 as p6
from tests.learning_v2.test_lora_composition_690 import assets, sha

LORA = "add-detail-xl"
PROMPT = f"a lighthouse at dusk <lora:{LORA}:0.8>"
WEIGHTS = [0.4, 0.8, 1.2]


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = next(p6.env.__wrapped__(tmp_path))
    resolver = {"value": assets()}
    environment.resolver = resolver
    monkeypatch.setattr(
        "src.learning.lora_inventory.registry_resolver",
        lambda _family, _registry=None: lambda name: resolver["value"](name),
    )
    yield environment
    environment.service.execution.close()
    environment.repository.close()


def record(prompt: str = PROMPT, **changes):
    return p6.picture_record(positive_prompt=prompt, **changes)


def design(prompt: str = PROMPT, values=WEIGHTS, images: int = 2, rec=None):
    recipe = phone.picture_recipe(rec or record(prompt))
    return recipe, phone.lora_design(recipe, values, images)


def payload(prompt: str = PROMPT, values=WEIGHTS, images: int = 2):
    recipe, chosen = design(prompt, values, images)
    return phone.lora_payload(recipe, p6.SHA, chosen, images)


# -- the pure rules ---------------------------------------------------------------------------------------------


def test_the_picture_lora_is_the_position_and_its_strength_is_read():
    assert lora_variant.picture_lora(PROMPT) == (LORA, 0.8)


@pytest.mark.parametrize(
    ("prompt", "needle"),
    [
        ("a lighthouse at dusk", "no LoRA"),
        ("x <lora:a:0.5> <lora:b:0.7>", "2 LoRAs"),
        ("x <lora:a:0.5> <lora:A:0.7>", "more than once"),
        ("x <lyco:a:0.5>", "LyCORIS"),
        ("x <lora:a>", "malformed"),
    ],
)
def test_a_picture_that_is_not_one_lora_is_refused_with_why(prompt, needle):
    with pytest.raises(lora_variant.LoraVariantRefused) as refused:
        lora_variant.picture_lora(prompt)
    assert refused.value.code == "recipe_not_variable" and needle in refused.value.why


def test_strengths_are_ordered_distinct_and_inside_the_learning_bounds():
    assert lora_variant.strength_bounds() == (0.0, 2.0)
    found, notes = lora_variant.checked_weights([1.2, 0.4, 0])
    assert found == [0.0, 0.4, 1.2]
    assert any("lowest to highest" in note for note in notes) and any(
        "leaves the LoRA out" in note for note in notes
    )
    assert lora_variant.checked_weights([0.2, 0.40004])[0] == [0.2, 0.4]


@pytest.mark.parametrize(
    "values",
    [
        [0.5],
        [0.1] * 2,
        list(range(9)),
        [0.5, 2.01],
        [-0.1, 0.5],
        [0.5, float("nan")],
        [0.5, "x"],
        [0.5, True],
        "ab",
    ],
)
def test_strengths_outside_the_bounds_or_not_numbers_are_refused_not_moved(values):
    with pytest.raises(lora_variant.LoraVariantRefused) as refused:
        lora_variant.checked_weights(values)
    assert refused.value.code == "setting_invalid"


def test_the_bounds_agree_with_the_learning_variable_and_lora_composition():
    from src.learning.variable_metadata import get_variable_by_internal_name

    meta = get_variable_by_internal_name(lora_variant.PHONE_VARIABLE)
    assert meta is not None
    assert (meta.constraints["min_strength"], meta.constraints["max_strength"]) == (
        0.0,
        lc.MAX_STRENGTH,
    )


def test_the_phone_is_offered_the_variable_with_the_learning_bounds():
    entry = {v["key"]: v for v in phone.test_variables({})}[lora_variant.PHONE_VARIABLE]
    assert entry == {
        "key": "lora_strength",
        "label": "LoRA Strength",
        "stage": "txt2img",
        "kind": "number",
        "min": 0.0,
        "max": 2.0,
        "step": 0.1,
    }


@pytest.mark.parametrize(
    ("values", "images", "code"),
    [
        ([0.5, 3.0], 1, "setting_invalid"),
        ([0.5, 1.0], 5, "setting_invalid"),
        ([0.5, 1.0], 0, "setting_invalid"),
        ([0.5], 1, "setting_invalid"),
    ],
)
def test_a_design_loramposition_would_refuse_is_refused_before_preview(values, images, code):
    with pytest.raises(phone.TestRefused) as refused:
        design(values=values, images=images)
    assert refused.value.code == code and refused.value.why


def test_a_picture_without_a_lora_is_refused_with_why():
    with pytest.raises(phone.TestRefused) as refused:
        design("a lighthouse at dusk")
    assert refused.value.code == "recipe_not_variable" and "no LoRA" in refused.value.why


def test_the_id_depends_on_the_lora_the_strengths_and_the_picture():
    first = payload()["current_experiment"]["experiment_id"]
    assert first == payload()["current_experiment"]["experiment_id"]
    assert first != payload(values=[0.4, 0.8])["current_experiment"]["experiment_id"]
    assert first.startswith(phone.PHONE_PREFIX)


# -- freeze and admission ---------------------------------------------------------------------------------------


def test_four_pictures_per_strength_are_accepted_for_eight_strengths(env):
    weights = [0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.4, 1.6]

    prepared = phone.prepare_lora_strength_test(
        env.service, env.context, payload(values=weights, images=4)
    )

    assert len(prepared.records) == 8
    assert prepared.experiment.images_per_value == 4
    assert sum(v.planned_images for v in prepared.state.plan) == 32


def test_the_desktop_bound_of_three_pictures_is_unchanged():
    spec = {
        "operation": lc.ADD_REMOVE,
        "original": LORA,
        "candidates": [{"name": LORA, "weight": 0.4}, {"name": LORA, "weight": 0.8}],
    }
    assert "three images" in lc.validation_error(spec, PROMPT, 4)
    assert lc.validation_error(spec, PROMPT, 3) == ""
    assert lc.validation_error({**spec, "max_images": 4}, PROMPT, 4) == ""
    assert "four images" in lc.validation_error({**spec, "max_images": 4}, PROMPT, 5)


def test_prepare_freezes_the_lora_identity_and_compiles_one_job_per_strength(env):
    prepared = phone.prepare_lora_strength_test(env.service, env.context, payload())

    assert len(prepared.records) == 3
    snapshot = thaw_snapshot(prepared.experiment.execution_snapshot_json)
    assert snapshot["study_type"] == lc.STUDY_TYPE
    section = lc.frozen_section(snapshot)
    assert section["operation"] == lc.ADD_REMOVE and section["original"] == LORA
    assert section["assets"][LORA]["sha256"] == sha(LORA)
    assert [c["weight"] for c in section["candidates"]] == WEIGHTS
    assert [c["asset"]["sha256"] for c in section["candidates"]] == [sha(LORA)] * 3
    # Every compiled job executes exactly its strength, and only that LoRA differs (invariant 7: the executed prompt).
    for record_, weight in zip(prepared.records, WEIGHTS, strict=True):
        assert lora_variant.validate_lora_variant(record_.positive_prompt, LORA, weight) == ""
        assert [(t.name, t.weight) for t in record_.provenance.lora_tags] == [(LORA, weight)]
    stripped = {
        lora_variant.apply_lora_variant(r.positive_prompt, LORA, 0) for r in prepared.records
    }
    assert len(stripped) == 1
    assert env.repository.count() == 0
    [handle] = env.store.list_handles()
    assert env.store.load_session(handle.experiment_id)["current_experiment"]["metadata"][
        phone.PHONE_KEY
    ]["lora"]["arms"] == {
        "A": "add-detail-xl at 0.4",
        "B": "add-detail-xl at 0.8",
        "C": "add-detail-xl at 1.2",
    }


def test_a_zero_strength_candidate_leaves_the_lora_out(env):
    prepared = phone.prepare_lora_strength_test(env.service, env.context, payload(values=[0, 0.8]))

    first, second = prepared.records
    assert "<lora:" not in first.positive_prompt and ":0" not in first.positive_prompt
    assert lora_variant.validate_lora_variant(second.positive_prompt, LORA, 0.8) == ""


def test_the_same_test_prepares_twice_to_the_same_jobs_and_admission_goes_through_learning(env):
    first = phone.prepare_lora_strength_test(env.service, env.context, payload())
    second = phone.prepare_lora_strength_test(env.service, env.context, payload())
    assert first.fingerprint == second.fingerprint and len(env.store.list_handles()) == 1

    owned = [replace(r, job_id=f"phone-job-{i}") for i, r in enumerate(second.records)]
    admitted = phone.admit_test(env.service, second, owned)

    assert admitted == ["phone-job-0", "phone-job-1", "phone-job-2"] and env.repository.count() == 3
    saved = env.store.load_session(second.experiment.experiment_id)
    metadata = saved["current_experiment"]["metadata"]
    assert metadata["qualification_batch"]["admission"] == "confirmed"
    assert metadata[phone.PHONE_KEY]["source_sha256"] == p6.SHA
    with pytest.raises(phone.TestRefused) as again:
        phone.prepare_lora_strength_test(env.service, env.context, payload())
    assert again.value.code == "no_change"


@pytest.mark.parametrize("status", ["missing", "ambiguous", "incompatible"])
def test_a_lora_the_registry_cannot_identify_refuses_preview_and_saves_nothing(env, status):
    env.resolver["value"] = assets(
        **{LORA: lc.LoraAsset(LORA, status, reason="not in the registry")}
    )

    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_lora_strength_test(env.service, env.context, payload())

    assert refused.value.code == "compile_failed" and LORA in refused.value.why
    assert env.store.list_handles() == [] and env.repository.count() == 0


def test_a_lora_without_a_verified_hash_is_refused(env):
    env.resolver["value"] = assets(
        **{LORA: lc.LoraAsset(LORA, lc.STATUS_COMPATIBLE, sha256="", family="sdxl")}
    )

    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_lora_strength_test(env.service, env.context, payload())

    assert "SHA-256" in refused.value.why and env.store.list_handles() == []


def test_a_lora_whose_hash_changed_after_preview_is_refused_at_the_next_compile(env):
    phone.prepare_lora_strength_test(env.service, env.context, payload())
    env.resolver["value"] = assets(
        **{LORA: lc.LoraAsset(LORA, lc.STATUS_COMPATIBLE, sha256="ff" * 32, family="sdxl")}
    )

    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_lora_strength_test(env.service, env.context, payload())

    assert refused.value.code == "compile_failed" and "identity changed" in refused.value.why
    assert env.repository.count() == 0


def test_a_lora_that_vanished_after_preview_is_refused_at_the_next_compile(env):
    phone.prepare_lora_strength_test(env.service, env.context, payload())
    env.resolver["value"] = assets(**{LORA: lc.LoraAsset(LORA, lc.STATUS_MISSING)})

    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_lora_strength_test(env.service, env.context, payload())

    assert "unavailable" in refused.value.why


def test_a_different_draft_under_the_same_id_is_refused(env):
    phone.prepare_lora_strength_test(env.service, env.context, payload())
    other = payload()
    other["current_experiment"]["metadata"][lc.STUDY_TYPE]["candidates"][0]["weight"] = 0.1

    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_lora_strength_test(env.service, env.context, other)
    assert refused.value.code == "compile_failed"


@pytest.mark.parametrize("other_family", ["flux-2-klein-4b-fp8.safetensors", "sd1"])
def test_a_checkpoint_that_is_positively_another_family_is_refused_by_the_n1b_rule(
    env, other_family
):
    from tests.learning_v2.test_model_comparison_140 import policy

    recipe = phone.picture_recipe(record())
    other = replace(env.context, target=replace(env.context.target, policy=policy(other_family)))

    with pytest.raises(phone.TestRefused) as refused:
        phone.require_sdxl_target(other, recipe)

    assert refused.value.code == "model_family_refused" and refused.value.why
    # The same recipe on the SDXL target is allowed.
    phone.require_sdxl_target(env.context, recipe)
