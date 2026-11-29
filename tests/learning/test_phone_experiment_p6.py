"""PHONE-CONTROL P6: a Learning test from the phone, through Learning's own compiler and admission.

Real ``compile_qualification_state`` (the desktop's Queue Selected compiler), a real ``QualificationBatchService``
and ``LearningExecutionController`` over a real ``JobService`` and a temp SQLite repository. No backend or GPU.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from src.controller.job_service import JobService
from src.gui.controllers.model_evidence_proposals import compile_qualification_state
from src.gui.learning_state import LearningState
from src.learning import phone_experiment as phone
from src.learning.execution_controller import LearningExecutionController
from src.learning.experiment_store import LearningExperimentStore
from src.learning.qualification_batch import QualificationBatchService
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from tests.controller.test_job_service_unit import FakeRunner
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.learning_v2.test_evidence_autopilot_800 import context as context_fixture

SHA = "ab" * 32


def picture_record(**changes):
    options = {
        "positive_prompt": "a lighthouse at dusk",
        "negative_prompt": "blurry",
        "seed": 1234,
        "config": {"model": "test.safetensors", "width": 1024, "height": 1024},
        "backend_options": {"image": {"backend_id": "forge_webui"}},
        "stage_chain": (
            make_stage_config(
                stage_type="txt2img",
                model="test.safetensors",
                steps=30,
                cfg_scale=7.0,
                sampler_name="Euler",
                scheduler="Normal",
            ),
        ),
    }
    options.update(changes)
    return make_pipeline_njr(**options)


@pytest.fixture
def env(tmp_path):
    context = context_fixture.__wrapped__(tmp_path)
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    jobs = JobService(
        JobQueue(repository=repository), runner=FakeRunner(), require_normalized_records=True
    )
    execution = LearningExecutionController(LearningState(), jobs)
    store = LearningExperimentStore(tmp_path / "experiments")
    service = QualificationBatchService(store, execution, compile_qualification_state)
    yield SimpleNamespace(context=context, repository=repository, store=store, service=service)
    execution.close()
    repository.close()


def payload(variable="cfg_scale", values=(5.0, 6.5, 8.0), images=2, record=None):
    recipe = phone.picture_recipe(record or picture_record())
    return phone.picture_payload(recipe, SHA, variable, list(values), images)


def test_a_picture_recipe_is_its_txt2img_baseline_and_prompts():
    recipe = phone.picture_recipe(picture_record())

    section = recipe.baseline["txt2img"]
    assert section["model"] == "test.safetensors" and section["seed"] == 1234
    assert (section["steps"], section["cfg_scale"], section["sampler_name"]) == (30, 7.0, "Euler")
    assert recipe.baseline["pipeline"]["txt2img_enabled"] is True
    assert recipe.baseline["pipeline"]["adetailer_enabled"] is False
    assert (recipe.prompt, recipe.negative) == ("a lighthouse at dusk", "blurry")


def test_the_pictures_own_seed_is_used_when_given():
    assert phone.picture_recipe(picture_record(), seed=99).baseline["txt2img"]["seed"] == 99


@pytest.mark.parametrize(
    "record",
    [
        lambda: picture_record(stage_chain=(make_stage_config(stage_type="img2img"),)),
        lambda: picture_record(seed=None),
    ],
)
def test_a_picture_not_made_by_a_recorded_txt2img_recipe_is_refused(record):
    with pytest.raises(phone.TestRefused):
        phone.picture_recipe(record())


@pytest.mark.parametrize(
    "values, expected, noted",
    [
        ([8, 5, 6.5], [5.0, 6.5, 8.0], True),
        ([5, 6.5, 8], [5.0, 6.5, 8.0], False),
        ([0, 2], [1.0, 2.0], True),
    ],
)
def test_numbers_are_ordered_and_clamped_and_said_so(values, expected, noted):
    found, notes = phone.checked_values("cfg_scale", values, {})

    assert found == expected and bool(notes) is noted


@pytest.mark.parametrize(
    "variable, values, code",
    [
        ("cfg_scale", [5, 6, 9], "setting_invalid"),  # uneven
        ("cfg_scale", [5], "setting_invalid"),
        ("cfg_scale", list(range(1, 11)), "setting_invalid"),  # more than 8
        ("steps", [20, 25.5], "setting_invalid"),
        ("cfg_scale", [40, 50], "no_change"),  # both clamp to 30
        ("denoise_strength", [0.2, 0.4], "setting_unknown"),
        ("sampler", ["Euler", "Nope"], "choice_unavailable"),
        ("sampler", ["Euler", "Euler"], "choice_unavailable"),
    ],
)
def test_values_that_learning_cannot_sweep_are_refused(variable, values, code):
    with pytest.raises(phone.TestRefused) as refused:
        phone.checked_values(variable, values, {"samplers": ["Euler", "DPM++ 2M"]})
    assert refused.value.code == code


def test_steps_are_whole_numbers():
    assert phone.checked_values("steps", [20, 30, 40], {})[0] == [20, 30, 40]


def test_prepare_compiles_every_value_and_saves_only_the_frozen_draft(env):
    prepared = phone.prepare_picture_test(env.service, env.context, payload())

    assert len(prepared.records) == 3
    assert [v.param_value for v in prepared.state.plan] == [5.0, 6.5, 8.0]
    assert {r.config["txt2img"]["cfg_scale"] for r in prepared.records} == {5.0, 6.5, 8.0}
    identity = prepared.experiment.experiment_id
    assert identity.startswith(phone.PHONE_PREFIX)
    saved = env.store.load_session(identity)
    assert saved["current_experiment"]["execution_snapshot_json"]
    assert [item["job_id"] for item in saved["plan"]] == ["", "", ""]
    assert env.repository.count() == 0


def test_two_prepares_of_the_same_test_compile_the_same_jobs(env, monkeypatch):
    first = phone.prepare_picture_test(env.service, env.context, payload())

    # Build Preview stamps its own time into the snapshot; the second prepare must not freeze again.
    class Later(datetime):
        @classmethod
        def utcnow(cls):
            return datetime(2099, 1, 1)

    monkeypatch.setattr("src.learning.ordinary_snapshot.datetime", Later)
    second = phone.prepare_picture_test(env.service, env.context, payload())

    assert first.fingerprint == second.fingerprint
    assert len(env.store.list_handles()) == 1
    other = phone.prepare_picture_test(env.service, env.context, payload(values=(5.0, 7.0)))
    assert other.fingerprint != first.fingerprint


def test_admission_saves_the_experiment_and_admits_through_learning(env):
    prepared = phone.prepare_picture_test(env.service, env.context, payload())
    owned = [replace(record, job_id=f"phone-job-{i}") for i, record in enumerate(prepared.records)]

    admitted = phone.admit_test(env.service, prepared, owned)

    assert admitted == ["phone-job-0", "phone-job-1", "phone-job-2"]
    assert env.repository.count() == 3
    saved = env.store.load_session(prepared.experiment.experiment_id)
    assert [item["job_id"] for item in saved["plan"]] == admitted
    metadata = saved["current_experiment"]["metadata"]
    assert metadata["qualification_batch"]["admission"] == "confirmed"
    assert metadata[phone.PHONE_KEY]["source_sha256"] == SHA
    # The same test again is found, not made twice.
    with pytest.raises(phone.TestRefused) as again:
        phone.prepare_picture_test(env.service, env.context, payload())
    assert again.value.code == "no_change"


def test_a_resource_variable_sweeps_the_chosen_names(env):
    prepared = phone.prepare_picture_test(
        env.service, env.context, payload("sampler", ("Euler", "DPM++ 2M"), 1)
    )

    assert [r.config["txt2img"]["sampler_name"] for r in prepared.records] == ["Euler", "DPM++ 2M"]


def test_a_model_learning_cannot_test_is_refused_at_prepare(env):
    record = picture_record(config={"model": "unknown.safetensors", "width": 1024, "height": 1024})
    record = replace(
        record,
        stages=(replace(record.stages[0], model="unknown.safetensors"),),
    )
    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_picture_test(env.service, env.context, payload(record=record))
    assert refused.value.code == "compile_failed"
    assert env.repository.count() == 0
