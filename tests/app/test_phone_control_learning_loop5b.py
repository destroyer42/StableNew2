"""LEARN-LOOP LOOP-5b on the PC: a LoRA's strength as a phone Learning test, end to end.

Hermetic, on the rig of ``test_phone_control_learning``: the real RG-140 steps against a fake gateway, a real
``QualificationBatchService`` and ``JobService`` over temp stores, a fake registry resolver for the LoRA's identity, and
the sitting answered through the real RG-170 ``apply_answers``. No backend, GPU or display.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from src.app.phone_control import learning
from src.learning import lora_composition as lc
from src.learning import lora_variant
from src.learning import phone_experiment as phone
from src.learning.experiment_execution import thaw_snapshot
from src.queue.job_model import JobStatus
from src.video.video_eval_rating_task import apply_answers, is_rated, load_rating_specs
from tests.app.test_phone_control_learning import LearningEnv, answers, refused, section
from tests.learning.test_phone_experiment_p6 import picture_record
from tests.learning_v2.test_lora_composition_690 import assets, sha

LORA = "add-detail-xl"
PROMPT = f"a lighthouse at dusk <lora:{LORA}:0.8>"


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = LearningEnv(tmp_path, monkeypatch)
    environment.pair()
    # LoRA Composition builds its resolver with a policy callback; the P6 stand-in takes no arguments.
    from src.generation_profiles import identity

    plain_resolver = identity.ModelIdentityResolver
    monkeypatch.setattr(identity, "ModelIdentityResolver", lambda *_a, **_k: plain_resolver())
    environment.source = picture_record(positive_prompt=PROMPT)
    environment.registry = {"value": assets()}
    monkeypatch.setattr(
        "src.learning.lora_inventory.registry_resolver",
        lambda _family, _registry=None: lambda name: environment.registry["value"](name),
    )
    yield environment
    environment.close()


def lora_test(env, **params):
    values = {
        "variable": lora_variant.PHONE_VARIABLE,
        "values": [0.4, 0.8, 1.2],
        "images_per_value": 2,
        **params,
    }
    record = env.control("learning_experiment", env.item(), **values)
    return record, env.answer(record)


def why(ack: dict) -> str:
    return str(ack["receipt"].get("result", {}).get("learning_experiment", {}).get("why", ""))


def finish(env, job_id: str, folder: Path, colour: str, *, wrong: bool = False) -> None:
    """The job ends as the runner would report it, reading back the prompt LoRA Composition froze for it."""

    record = env.repository.get_job_model(job_id)
    variant = env.execution._job_to_variant[job_id]
    saved = env.store.load_session(variant.experiment_id)
    snapshot = thaw_snapshot(saved["current_experiment"]["execution_snapshot_json"])
    candidate = lc.frozen_candidate(snapshot, variant.param_value)
    positive = candidate["expected_positive"]
    if wrong:
        positive = positive.replace(f"{LORA}:", f"{LORA}:9", 1)
    paths = []
    for index in range(2):
        path = folder / f"{job_id}-{index}.png"
        Image.new("RGB", (16, 16), colour).save(path)
        paths.append(path)
    result = {
        "variants": [
            {
                "output_paths": [str(p) for p in paths],
                "all_seeds": [1234, 1235],
                "final_prompt": positive,
                "final_negative_prompt": candidate["expected_negative"],
            }
        ]
    }
    job = env.repository.transition_job(record, JobStatus.RUNNING)
    job = env.repository.transition_job(job, JobStatus.COMPLETED, result=result)
    env.jobs._emit("job_finished", job)


# -- the control ------------------------------------------------------------------------------------------------


def test_the_phone_is_offered_the_variable_and_the_schema_accepts_it(env):
    body = section(env)

    keys = [v["key"] for v in body["variables"]]
    assert keys[-1] == lora_variant.PHONE_VARIABLE
    entry = body["variables"][-1]
    assert (entry["kind"], entry["min"], entry["max"]) == ("number", 0.0, 2.0)


def test_a_prepare_shows_the_lora_test_and_queues_nothing(env):
    _prepared, ack = lora_test(env)

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Test LoRA Strength on this picture"
    assert (summary["job_count"], summary["queue_position"]) == (3, "last")
    assert summary["lines"][0] == (
        f"Tests the strength of {LORA} on this picture's recipe: 0.4, 0.8, 1.2."
    )
    text = " ".join(summary["lines"])
    assert "the picture was made at 0.8" in text and sha(LORA)[:12] in text
    assert "6 pictures: 2 per value" in text
    assert env.submitted == []
    [handle] = env.store.list_handles()  # the frozen draft only
    assert [item["job_id"] for item in env.store.load_session(handle.experiment_id)["plan"]] == [
        "",
        "",
        "",
    ]


def test_the_phones_largest_choice_of_four_pictures_per_strength_is_prepared_and_admitted(env):
    prepared, ack = lora_test(env, images_per_value=4)

    summary = ack["receipt"]["action_summary"]
    assert (summary["job_count"], ack["outcome"]) == (3, "applied"), ack
    assert "12 pictures: 4 per value" in " ".join(summary["lines"])

    done = env.confirm(prepared, ack)

    assert done["outcome"] == "applied", done
    assert len(done["receipt"]["job_ids"]) == 3


def test_a_confirm_admits_one_job_per_strength_through_learning(env):
    prepared, ack = lora_test(env)

    done = env.confirm(prepared, ack)

    assert done["outcome"] == "applied", done
    job_ids = done["receipt"]["job_ids"]
    experiment_id = done["receipt"]["result"]["learning_experiment"]["experiment"]
    [(records, _policy)] = env.submitted
    assert [r.job_id for r in records] == job_ids and len(job_ids) == 3
    for record, weight in zip(records, (0.4, 0.8, 1.2), strict=True):
        assert lora_variant.validate_lora_variant(record.positive_prompt, LORA, weight) == ""
        assert record.provenance.learning_context.experiment_id == experiment_id
    saved = env.store.load_session(experiment_id)
    metadata = saved["current_experiment"]["metadata"]
    assert metadata["qualification_batch"]["admission"] == "confirmed"
    assert metadata["study_type"] == lc.STUDY_TYPE and phone.PHONE_KEY in metadata
    env.runner.run_njr.assert_not_called()
    again = env.answer(env.confirm_control(prepared, ack["receipt"]["action_summary"]["revision"]))
    assert again["outcome"] == "duplicate" and len(env.submitted) == 1
    assert refused(lora_test(env)[1]) == "no_change"


@pytest.mark.parametrize(
    ("params", "detail", "needle"),
    [
        ({"values": [0.5, 2.5]}, "setting_invalid", "outside"),
        ({"values": [-0.5, 1.0]}, "setting_invalid", "outside"),
        ({"card": {"id": "prp-" + "a" * 16, "revision": "b" * 24}}, "operation_unsupported", ""),
    ],
)
def test_a_lora_test_learning_cannot_make_is_refused_and_queues_nothing(
    env, params, detail, needle
):
    ack = lora_test(env, **params)[1]

    assert refused(ack) == detail
    assert needle in why(ack)
    assert env.submitted == [] and env.store.list_handles() == []


def test_a_picture_without_a_lora_is_refused_with_why(env):
    env.source = picture_record(positive_prompt="a lighthouse at dusk")

    ack = lora_test(env)[1]

    assert refused(ack) == "recipe_not_variable" and "no LoRA" in why(ack)
    assert env.submitted == []


def test_a_picture_with_two_loras_is_refused_with_why(env):
    env.source = picture_record(positive_prompt=PROMPT + " <lora:other:0.5>")

    ack = lora_test(env)[1]

    assert refused(ack) == "recipe_not_variable" and "2 LoRAs" in why(ack)


@pytest.mark.parametrize("status", ["missing", "ambiguous"])
def test_a_lora_the_registry_cannot_identify_is_refused_with_why(env, status):
    env.registry["value"] = assets(**{LORA: lc.LoraAsset(LORA, status, reason="not in registry")})

    ack = lora_test(env)[1]

    assert refused(ack) == "compile_failed" and LORA in why(ack)
    assert env.submitted == [] and env.store.list_handles() == []


def test_a_lora_that_changed_between_prepare_and_confirm_admits_nothing(env):
    prepared, ack = lora_test(env)
    env.registry["value"] = assets(
        **{LORA: lc.LoraAsset(LORA, lc.STATUS_COMPATIBLE, sha256="ff" * 32, family="sdxl")}
    )

    done = env.confirm(prepared, ack)

    assert done["outcome"] == "refused" and done["receipt"]["detail"] == "compile_failed"
    assert "identity changed" in why(done)
    assert env.submitted == [] and env.repository.count() == 0


def test_a_checkpoint_of_another_family_is_refused_before_anything_is_saved(env, monkeypatch):
    from tests.learning_v2.test_model_comparison_140 import policy

    real = phone.planning_context

    def klein(model, baseline, resources, **kwargs):
        context = real(model, baseline, resources, **kwargs)
        target = replace(context.target, policy=policy("flux-2-klein-4b-fp8.safetensors"))
        return replace(context, target=target)

    monkeypatch.setattr(phone, "planning_context", klein)

    ack = lora_test(env)[1]

    assert refused(ack) == "model_family_refused" and why(ack)
    assert env.submitted == [] and env.store.list_handles() == []


# -- the sitting ------------------------------------------------------------------------------------------------


def test_an_ended_lora_test_comes_back_as_a_blind_sitting_and_scores_become_learning_ratings(
    env, tmp_path
):
    prepared, ack = lora_test(env)
    done = env.confirm(prepared, ack)
    experiment_id = done["receipt"]["result"]["learning_experiment"]["experiment"]
    shown = section(env)["experiments"][0]
    assert shown["variable"] == "LoRA Strength" and shown["phone"] is True
    assert shown["values"] == [f"{LORA} at 0.4", f"{LORA} at 0.8", f"{LORA} at 1.2"]
    folder = tmp_path / "out"
    folder.mkdir()
    for job_id, colour in zip(done["receipt"]["job_ids"], ("red", "green", "blue"), strict=True):
        finish(env, job_id, folder, colour)

    entry = section(env)["experiments"][0]
    assert entry["state"] == "review" and entry["images"] == 6 and entry["rate"]
    [(_path, spec, _error)] = load_rating_specs(learning.rating_folder(env.context))
    assert spec.task_id == learning.task_id_for(experiment_id) and len(spec.items) == 6
    # Blind: the phone's items carry no strength; the key does, and only reveals after the submit.
    sent = json.dumps(
        [
            {k: v for k, v in item.items() if k != "clips"}
            | {"clips": [{"clip_id": c["clip_id"], "label": c["label"]} for c in item["clips"]]}
            for item in spec.items
        ]
    )
    assert "0.4" not in sent and LORA not in sent
    key = json.loads(
        (
            learning.rating_folder(env.context) / "learning_rating" / f"{spec.task_id}.key.json"
        ).read_text(encoding="utf-8")
    )["key"]
    assert sorted({arm["c1"] for arm in key.values()}) == [
        f"{LORA} at 0.4",
        f"{LORA} at 0.8",
        f"{LORA} at 1.2",
    ]

    reveal = apply_answers(spec, answers(spec, lambda n: str(1 + n % 5)))

    rows = [json.loads(line) for line in env.records.read_text(encoding="utf-8").splitlines()]
    ratings = [r for r in rows if r["metadata"].get("experiment_id") == experiment_id]
    assert len(ratings) == 6 and is_rated(spec)
    assert {r["metadata"]["record_kind"] for r in ratings} == {"learning_experiment_rating"}
    # The ratings carry the LoRA Composition evidence: asset identity, requested strength, controlled readback.
    facts = [r["metadata"][lc.STUDY_TYPE] for r in ratings]
    assert {f["requested_strength"] for f in facts} == {0.4, 0.8, 1.2}
    assert {f["asset"]["sha256"] for f in facts} == {sha(LORA)}
    assert all(f["controlled_evidence_valid"] is True for f in facts), facts
    assert {r["metadata"]["study_type"] for r in ratings} == {lc.STUDY_TYPE}
    assert reveal[0]["title"] == "Per arm"
    assert sorted(row[0] for row in reveal[0]["rows"]) == [
        f"{LORA} at 0.4",
        f"{LORA} at 0.8",
        f"{LORA} at 1.2",
    ]


def test_a_readback_with_another_strength_is_not_controlled_evidence(env, tmp_path):
    prepared, ack = lora_test(env, values=[0.4, 0.8])
    done = env.confirm(prepared, ack)
    folder = tmp_path / "out"
    folder.mkdir()
    first, second = done["receipt"]["job_ids"]
    finish(env, first, folder, "red")
    finish(env, second, folder, "green", wrong=True)

    section(env)
    [(_path, spec, _error)] = load_rating_specs(learning.rating_folder(env.context))
    apply_answers(spec, answers(spec, lambda n: "3"))

    rows = [json.loads(line) for line in env.records.read_text(encoding="utf-8").splitlines()]
    facts = {
        r["metadata"][lc.STUDY_TYPE]["requested_strength"]: r["metadata"][lc.STUDY_TYPE]
        for r in rows
        if lc.STUDY_TYPE in r["metadata"]
    }
    assert facts[0.4]["controlled_evidence_valid"] is True
    assert facts[0.8]["controlled_evidence_valid"] is False
    assert facts[0.8]["runtime_lora_readback_status"] == "lora_composition_strength_mismatch"
