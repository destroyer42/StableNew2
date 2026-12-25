"""PHONE-CONTROL P6 on the PC: Learning tests from the phone, through Learning's own compiler and admission.

Hermetic: the phone request goes through the real RG-140 steps (``GatewayActions``, ``RecordApplier``) against a fake
gateway that checks every payload against the schema. The Learning tab is stood in for by its real parts: a
``QualificationBatchService`` with the desktop's compiler over a temp Experiment Library, a real
``LearningExecutionController`` and a real ``JobService`` over a temp repository whose runner must never be called.
The ended test's sitting is answered through the real RG-170 ``apply_answers``. No backend, GPU or display.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app import site_phone_followup
from src.app.phone_control import learning, registry
from src.app.phone_control.plan import ControlContext
from src.app.review_gateway_actions import GatewayActions, admission_claim
from src.app.review_gateway_apply import RecordApplier
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_admission import admit_phone_records
from src.app.site_phone_queue import PHONE_SUBMISSION, gateway_owner
from src.controller.submission_policy_v26 import SubmissionPolicy
from src.generation_profiles.evidence_baseline import baseline_catalog
from src.gui.controllers.learning_controller import LearningController
from src.gui.controllers.model_evidence_proposals import compile_qualification_state
from src.gui.learning_state import LearningExperiment, LearningState
from src.learning import learning_rating
from src.learning import phone_experiment as phone
from src.learning.execution_controller import LearningExecutionController
from src.learning.experiment_store import LearningExperimentStore
from src.learning.learning_record import LearningRecordWriter
from src.learning.qualification_batch import QualificationBatchService
from src.queue.job_model import JobStatus
from src.video.video_eval_rating_task import apply_answers, is_rated, load_rating_specs
from tests.app.test_phone_control_flow import ControlEnv
from tests.helpers.review_gateway_fakes import validate_def
from tests.learning.test_phone_experiment_p6 import picture_record
from tests.learning_v2.test_profile_publication_660 import make_publication

RESOURCES = {
    "models": ["test.safetensors"],
    "samplers": ["Euler", "DPM++ 2M", "odd/name"],
    "schedulers": ["Normal", "Karras", "Automatic"],
    "vaes": [],
}
BASELINE = {
    "txt2img": {
        "model": "test.safetensors",
        "vae": "",
        "steps": 30,
        "cfg_scale": 7.0,
        "sampler_name": "Euler",
        "scheduler": "Normal",
        "width": 1024,
        "height": 1024,
        "seed": 42,
    },
    "backend_options": {"image": {"backend_id": "forge_webui"}},
}


class LearningEnv(ControlEnv):
    """The phone-control rig with the real Learning handler and a stand-in Learning tab made of its real parts."""

    def __init__(self, tmp_path: Path, monkeypatch: Any) -> None:
        super().__init__(tmp_path)
        resolver = make_publication(tmp_path).resolver
        monkeypatch.setattr(
            "src.generation_profiles.identity.ModelIdentityResolver", lambda: resolver
        )
        monkeypatch.setattr(
            "src.generation_profiles.evidence_catalog.load_operator_catalog", baseline_catalog
        )
        self.source = picture_record()
        monkeypatch.setattr(
            site_phone_followup, "verified_history_source", lambda *_args: (self.source, "fp")
        )
        self.records = tmp_path / "learning.jsonl"
        self.store = LearningExperimentStore(tmp_path / "experiments")
        self.execution = LearningExecutionController(LearningState(), self.jobs)
        self.service = QualificationBatchService(
            self.store, self.execution, compile_qualification_state
        )
        visible = LearningState()
        visible.baseline_draft = {"config": json.loads(json.dumps(BASELINE)), "authoring": {}}
        visible.current_experiment = LearningExperiment(
            name="open", prompt_text="a lighthouse at dusk", metadata={"prompt_source": "custom"}
        )
        app_state = SimpleNamespace(resources=RESOURCES)
        controller = LearningController(
            visible, app_controller=SimpleNamespace(app_state=app_state)
        )
        self.tab = SimpleNamespace(
            qualification_batch=self.service,
            learning_controller=controller,
            learning_record_writer=LearningRecordWriter(self.records),
            experiment_store=self.store,
        )
        self.app = SimpleNamespace(
            main_window=SimpleNamespace(learning_tab=self.tab), job_service=self.jobs
        )
        host = SimpleNamespace(gateway_recorded=lambda _path: {})
        self.context = ControlContext(
            self.app, host, self.repository, self.root, self.records, self.ledger
        )

        def admit(owner, receipt, compiled, warnings, runs_next):
            return admit_phone_records(
                self.jobs,
                self.view,
                owner,
                receipt,
                compiled.kind,
                compiled.records,
                warnings,
                reprocess=compiled.reprocess,
                policy=SubmissionPolicy(),
                claim=admission_claim(compiled),
                provenance=compiled.provenance,
                submit=compiled.submit,
            )

        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            admit,
            owner_of=gateway_owner,
            clock=self.clock,
            admitted=lambda owner, receipt: self.view.receipt(owner, receipt)["job_ids"],
            controls=registry.CONTROLS,
            context=self.context,
        )
        self.applier = RecordApplier(
            self.ledger, self.root, self.records, active_inputs=set, actions=self.actions
        )
        self.sync._applier = self.applier

    def item(self) -> dict:
        return {"item": {"library_id": self.library_id, "sha256": self.sha}}

    def ask_test(self, **params: Any) -> tuple[dict, dict]:
        values = {"variable": "cfg_scale", "values": [5, 6.5, 8], "images_per_value": 2, **params}
        record = self.control("learning_experiment", self.item(), **values)
        return record, self.answer(record)

    def confirm(self, prepared: dict, ack: dict) -> dict:
        summary = ack["receipt"]["action_summary"]
        return self.answer(self.confirm_control(prepared, summary["revision"]))

    def close(self) -> None:
        self.execution.close()
        super().close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = LearningEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def answers(spec, score) -> list[dict]:
    return [
        {"item_id": item["item_id"], "clip_id": "c1", "values": {"overall": score(n)}, "notes": ""}
        for n, item in enumerate(spec.items)
    ]


def refused(ack: dict) -> str:
    assert ack["outcome"] == "refused", ack
    return ack["receipt"]["detail"]


def finish(env, job_id: str, folder: Path, colour: str) -> list[Path]:
    """The job ends as the runner would report it (two pictures each), through JobService's own event."""

    record = env.repository.get_job_model(job_id)
    paths = []
    for index in range(2):
        path = folder / f"{job_id}-{index}.png"
        Image.new("RGB", (16, 16), colour).save(path)
        paths.append(path)
    variant = next(v for v in [env.execution._job_to_variant[job_id]])
    result = {
        "variants": [
            {
                "output_paths": [str(p) for p in paths],
                "all_seeds": [1234, 1235],
                "final_prompt": "a lighthouse at dusk",
                "dispatched_settings": {"cfg_scale": variant.param_value},
                "backend_reported_settings": {"cfg_scale": variant.param_value},
            }
        ]
    }
    job = env.repository.transition_job(record, JobStatus.RUNNING)
    job = env.repository.transition_job(job, JobStatus.COMPLETED, result=result)
    env.jobs._emit("job_finished", job)
    return paths


# -- the controls -------------------------------------------------------------------------------------------------


def test_the_real_registry_handles_both_learning_controls() -> None:
    assert registry.CONTROLS["learning_experiment"] is learning.HANDLER
    assert registry.CONTROLS["learning_proposal"] is learning.HANDLER


def test_a_prepare_shows_the_test_and_queues_nothing(env):
    _prepared, ack = env.ask_test()

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Test CFG Scale on this picture"
    assert (summary["job_count"], summary["queue_position"]) == (3, "last")
    assert summary["lines"][0] == "Tests CFG Scale on this picture's recipe: 5, 6.5, 8."
    assert "seed 1234" in summary["lines"][1] and "Steps 30" in summary["lines"][1]
    assert "6 pictures: 2 per value, the same seeds for every value." in summary["lines"]
    assert env.submitted == []
    [handle] = env.store.list_handles()  # the frozen draft only
    assert [item["job_id"] for item in env.store.load_session(handle.experiment_id)["plan"]] == [
        "",
        "",
        "",
    ]


def test_a_confirm_admits_through_learning_with_the_phones_identities(env):
    prepared, ack = env.ask_test()

    done = env.confirm(prepared, ack)

    assert done["outcome"] == "applied", done
    job_ids = done["receipt"]["job_ids"]
    experiment_id = done["receipt"]["result"]["learning_experiment"]["experiment"]
    assert experiment_id.startswith(phone.PHONE_PREFIX) and len(job_ids) == 3
    [(records, _policy)] = env.submitted
    assert [r.job_id for r in records] == job_ids
    assert all(r.extra_metadata[PHONE_SUBMISSION]["kind"] == "followup" for r in records)
    assert {r.config["txt2img"]["cfg_scale"] for r in records} == {5.0, 6.5, 8.0}
    assert all(r.provenance.learning_context.experiment_id == experiment_id for r in records)
    # The Experiment Library holds it with the exact ids, as Learning's admission writes them ahead.
    saved = env.store.load_session(experiment_id)
    assert [item["job_id"] for item in saved["plan"]] == job_ids
    assert (
        saved["current_experiment"]["metadata"]["qualification_batch"]["admission"] == "confirmed"
    )
    # Learning tracks the jobs for their completion.
    assert set(job_ids) <= set(env.execution._job_to_variant)
    env.runner.run_njr.assert_not_called()

    again = env.answer(env.confirm_control(prepared, ack["receipt"]["action_summary"]["revision"]))
    assert again["outcome"] == "duplicate" and len(env.submitted) == 1
    # The same test asked for again is found, not made twice.
    assert refused(env.ask_test()[1]) == "no_change"


def test_a_waiting_request_is_made_when_it_arrives(env):
    record = env.control(
        "learning_experiment",
        env.item(),
        step="queue",
        variable="steps",
        values=[20, 30],
        images_per_value=1,
    )

    done = env.answer(record)

    assert done["outcome"] == "applied", done
    assert len(done["receipt"]["job_ids"]) == 2


@pytest.mark.parametrize(
    "params, detail",
    [
        ({"variable": "denoise_strength", "values": [0.2, 0.4]}, "setting_unknown"),
        ({"values": [5, 6, 9]}, "setting_invalid"),
        ({"variable": "sampler", "values": ["Euler", "Gone"]}, "choice_unavailable"),
        ({"values": [40, 50]}, "no_change"),
    ],
)
def test_a_test_learning_cannot_make_is_refused_and_queues_nothing(env, params, detail):
    assert refused(env.ask_test(**params)[1]) == detail
    assert env.submitted == []


def test_a_picture_the_pc_cannot_prove_is_refused(env, monkeypatch):
    def missing(*_args):
        raise SiteOutputError("followup_provenance_unverified")

    monkeypatch.setattr(site_phone_followup, "verified_history_source", missing)
    monkeypatch.setattr(site_phone_followup, "verified_recipe_source", missing)

    assert refused(env.ask_test()[1]) == "provenance_unverified"


def test_a_picture_not_made_by_txt2img_is_refused(env):
    env.source = replace(env.source, stages=(replace(env.source.stages[0], stage_type="img2img"),))

    assert refused(env.ask_test()[1]) == "recipe_not_variable"


def test_without_the_learning_tab_nothing_is_offered(env):
    env.app.main_window = None

    assert refused(env.ask_test()[1]) == "control_unavailable"


def test_a_proposed_test_is_queued_as_queue_selected_does(env):
    plan, runnable = phone.runnable_proposals(
        phone.planning_context("test.safetensors", BASELINE, RESOURCES)
    )
    proposal = runnable[0].proposal_id
    prepared = env.control("learning_proposal", {"proposal": proposal})
    ack = env.answer(prepared)

    summary = ack["receipt"]["action_summary"]
    assert summary["title"].startswith("Proposed test:"), summary
    assert "Prompt: a lighthouse at dusk" in summary["lines"]
    # Queue Selected's preflight saves the draft; nothing is queued.
    assert env.store.load_session(proposal) is not None and env.submitted == []

    done = env.confirm(prepared, ack)

    assert done["outcome"] == "applied", done
    saved = env.store.load_session(proposal)
    assert [item["job_id"] for item in saved["plan"]] == done["receipt"]["job_ids"]
    assert saved["current_experiment"]["metadata"][phone.PHONE_KEY]["proposal_id"] == proposal
    assert plan.plan_id


def test_a_proposal_that_is_not_proposed_now_is_refused(env):
    ack = env.answer(env.control("learning_proposal", {"proposal": "evidence800-" + "0" * 32}))

    assert refused(ack) == "choice_unavailable"


# -- the section and the sitting ----------------------------------------------------------------------------------


def section(env) -> dict:
    [found] = learning.LearningSectionSource(env.context)()
    validate_def(found.body, "section_body_learning")
    return dict(found.body)


def test_the_section_says_what_can_vary_what_is_proposed_and_the_objectives(env):
    body = section(env)

    assert body["model"] == "test.safetensors"
    assert [v["key"] for v in body["variables"]] == [
        "cfg_scale",
        "steps",
        "sampler",
        "scheduler",
        "model",
        "vae",
        "lora_strength",
    ]
    sampler = body["variables"][2]
    assert [c["id"] for c in sampler["choices"]] == ["Euler", "DPM++ 2M"]  # no path-like name
    assert body["limits"] == {"values": [2, 8], "images": [1, 4]}
    assert body["proposals"] and all(p["job_count"] >= 2 for p in body["proposals"])
    assert [o["id"] for o in body["objectives"]][:2] == ["works_here", "better_setting"]
    assert body["experiments"] == []


def test_an_ended_phone_test_gets_one_blind_sitting_and_its_scores_become_learning_ratings(
    env, tmp_path
):
    prepared, ack = env.ask_test()
    done = env.confirm(prepared, ack)
    experiment_id = done["receipt"]["result"]["learning_experiment"]["experiment"]
    job_ids = done["receipt"]["job_ids"]
    shown = section(env)["experiments"]
    assert shown[0]["id"] == experiment_id and shown[0]["state"] == "queued"
    assert shown[0]["phone"] is True and shown[0]["rate"] == ""
    assert load_rating_specs(learning.rating_folder(env.context)) == []

    folder = tmp_path / "out"
    folder.mkdir()
    pictures = {}
    for job_id, colour in zip(job_ids, ("red", "green", "blue"), strict=True):
        pictures[job_id] = finish(env, job_id, folder, colour)

    body = section(env)
    entry = body["experiments"][0]
    assert entry["state"] == "review" and entry["images"] == 6 and entry["rated"] == 0
    task_id = learning.task_id_for(experiment_id)
    assert entry["rate"] == task_id
    [(_path, spec, _error)] = load_rating_specs(learning.rating_folder(env.context))
    assert spec.task_id == task_id and spec.adapter == learning_rating.ADAPTER
    assert len(spec.items) == 6 and not is_rated(spec)
    # Blind: the phone is sent the item and clip ids and the picture, never the value.
    sent = json.dumps(
        [
            {
                **item,
                "clips": [{"clip_id": c["clip_id"], "label": c["label"]} for c in item["clips"]],
            }
            for item in spec.items
        ]
    )
    assert "6.5" not in sent and "CFG" not in sent
    # A second build registers nothing more.
    section(env)
    assert len(load_rating_specs(learning.rating_folder(env.context))) == 1

    given = answers(spec, lambda n: str(1 + n % 5))
    reveal = apply_answers(spec, given)

    rows = [json.loads(line) for line in env.records.read_text(encoding="utf-8").splitlines()]
    ratings = [r for r in rows if r["metadata"].get("experiment_id") == experiment_id]
    assert len(ratings) == 6
    assert {r["metadata"]["record_kind"] for r in ratings} == {"learning_experiment_rating"}
    assert all(r["metadata"]["frozen_experiment"]["schema_version"] == 3 for r in ratings)
    assert is_rated(spec)
    [per_value, which] = reveal
    assert per_value["title"] == "Per arm"
    assert sorted(row[0] for row in per_value["rows"]) == [
        "CFG Scale 5",
        "CFG Scale 6.5",
        "CFG Scale 8",
    ]
    assert which["title"] == "Which was which"
    # The same answers again write nothing; other scores are refused.
    apply_answers(spec, given)
    assert len(env.records.read_text(encoding="utf-8").splitlines()) == len(rows)
    changed = answers(spec, lambda n: "5" if 1 + n % 5 != 5 else "4")
    with pytest.raises(Exception) as conflict:
        apply_answers(spec, changed)
    assert getattr(conflict.value, "reason", "") == "already_rated"
    # Rated pictures now count in the section.
    assert section(env)["experiments"][0]["rated"] == 6


def test_a_changed_picture_refuses_the_whole_submission(env, tmp_path):
    prepared, ack = env.ask_test(values=[5, 6], images_per_value=1)
    done = env.confirm(prepared, ack)
    folder = tmp_path / "out"
    folder.mkdir()
    paths = [finish(env, job_id, folder, "red")[0] for job_id in done["receipt"]["job_ids"]]
    section(env)
    [(_path, spec, _error)] = load_rating_specs(learning.rating_folder(env.context))
    Image.new("RGB", (16, 16), "white").save(paths[0])

    with pytest.raises(Exception) as conflict:
        apply_answers(spec, answers(spec, lambda _n: "3"))
    assert getattr(conflict.value, "reason", "") == "clip_changed"
    assert not env.records.exists() or "learning_experiment_rating" not in env.records.read_text(
        encoding="utf-8"
    )


def test_a_library_session_without_a_usable_id_is_left_out_of_the_section(env):
    env.store.save_session(
        display_name="legacy",
        payload={
            "current_experiment": {"name": "legacy", "experiment_id": "legacy.one"},
            "plan": [],
        },
        experiment_id="legacy.one",
    )

    assert section(env)["experiments"] == []


# -- comparing models and VAEs (the PC's Controlled Variable study over its resource lists) --------------------------

OTHER_MODEL = "other.safetensors"
VAE_FILES = ["plain.vae.safetensors", "warm.vae.safetensors"]


def offer_resources(env, monkeypatch) -> dict[str, list[str]]:
    listed = {**RESOURCES, "models": ["test.safetensors", OTHER_MODEL], "vaes": VAE_FILES}
    monkeypatch.setattr(env.tab.learning_controller.app_controller.app_state, "resources", listed)
    return listed


def choices(env, key: str) -> dict[str, str]:
    """``{label: id}`` of one variable as the section offers it."""

    [spec] = [v for v in section(env)["variables"] if v["key"] == key]
    assert spec["kind"] == "choice"
    return {c["label"]: c["id"] for c in spec["choices"]}


@pytest.mark.parametrize(
    "variable, label, names",
    [
        ("model", "Model", ["test.safetensors", OTHER_MODEL]),
        ("vae", "VAE", VAE_FILES),
    ],
)
def test_a_model_or_vae_test_queues_the_pcs_controlled_variable_jobs(
    env, monkeypatch, variable, label, names
):
    offer_resources(env, monkeypatch)
    ids = choices(env, variable)
    assert list(ids) == names and not set(ids.values()) & set(names)  # opaque ids

    prepared, ack = env.ask_test(
        variable=variable, values=[ids[n] for n in names], images_per_value=1
    )
    summary = ack["receipt"]["action_summary"]
    assert summary["lines"][0] == f"Tests {label} on this picture's recipe: {', '.join(names)}."
    done = env.confirm(prepared, ack)

    assert done["outcome"] == "applied", done
    [(records, _policy)] = env.submitted
    made = [r.base_model if variable == "model" else r.stages[0].vae for r in records]
    assert made == names
    assert {r.seed for r in records} == {1234}
    assert len({r.positive_prompt for r in records}) == 1
    experiment_id = done["receipt"]["result"]["learning_experiment"]["experiment"]
    experiment = env.store.load_session(experiment_id)["current_experiment"]
    assert experiment["metadata"]["study_type"] == "controlled_variable"
    assert experiment["variable_under_test"] == label
    assert section(env)["experiments"][0]["values"] == names


def test_checkpoints_in_folders_are_offered_by_file_name_only(monkeypatch):
    names = [r"sdxl\one.safetensors", "other/two.safetensors"]

    found = {v["key"]: v for v in phone.test_variables({"models": names, "vaes": names})}

    for key in ("model", "vae"):
        assert [c["label"] for c in found[key]["choices"]] == [
            "one.safetensors",
            "two.safetensors",
        ]
        ids = [c["id"] for c in found[key]["choices"]]
        assert phone.checked_values(key, ids, {f"{key}s": names})[0] == names


def test_a_name_or_an_unlisted_id_is_not_a_model_choice(env, monkeypatch):
    offer_resources(env, monkeypatch)

    _record, ack = env.ask_test(variable="model", values=["test.safetensors", OTHER_MODEL])

    assert refused(ack) == "choice_unavailable"


def test_models_the_pc_will_not_compare_are_refused_with_its_reason(env, monkeypatch):
    offer_resources(env, monkeypatch)
    ids = choices(env, "model")
    monkeypatch.setattr(
        "src.learning.model_policy_service.compatible_context", lambda *_args: False
    )

    _record, ack = env.ask_test(variable="model", values=list(ids.values()), images_per_value=1)

    assert refused(ack) == "compile_failed"
    assert "incompatible policy envelope" in ack["receipt"]["result"]["learning_experiment"]["why"]
    assert env.submitted == [] and env.store.list_handles() == []
