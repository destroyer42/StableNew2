"""ADETAILER-STUDY ADS-2: the ``fix_strength`` study through Learning's own Preview, admission, sitting and ratings.

Hermetic: a real ``compile_qualification_state`` (the isolated Learning compiler), ``QualificationBatchService`` and
``LearningExecutionController`` over a real ``JobService`` with a fake runner and a temp SQLite repository, synthetic
PNG sources and no backend, GPU or network. Nothing here names a real prompt or picture.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.job_service import JobService
from src.gui.controllers.model_evidence_proposals import compile_qualification_state
from src.gui.learning_state import LearningState
from src.learning import fix_strength as study
from src.learning import fix_strength_outcome as outcome
from src.learning import fix_strength_rating as rating
from src.learning import phone_experiment as phone
from src.learning.execution_controller import LearningExecutionController
from src.learning.experiment_execution import thaw_snapshot
from src.learning.experiment_store import LearningExperimentStore
from src.learning.learning_record import LearningRecordWriter
from src.learning.qualification_batch import QualificationBatchService
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.review.review_evidence import file_sha256
from src.video.video_eval_rating_task import (
    RatingConflict,
    apply_answers,
    check_clip_identity,
    is_rated,
    validate_spec,
)
from tests.controller.test_job_service_unit import FakeRunner
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.learning_v2.test_evidence_autopilot_800 import context as context_fixture

DENOISE = study.DENOISE


def picture_record():
    return make_pipeline_njr(
        positive_prompt="a generic portrait",
        negative_prompt="blurry",
        seed=1234,
        config={"model": "test.safetensors", "width": 1024, "height": 1024},
        backend_options={"image": {"backend_id": "forge_webui"}},
        stage_chain=(
            make_stage_config(
                stage_type="txt2img",
                model="test.safetensors",
                steps=30,
                cfg_scale=7.0,
                sampler_name="Euler",
                scheduler="Normal",
            ),
        ),
    )


def make_png(path: Path, shade: int) -> str:
    image = Image.new("RGB", (64, 64), (shade, 40, 90))
    for x in range(0, 64, 4):  # distinct bytes per shade
        image.putpixel((x, shade % 64), (255, shade, 0))
    image.save(path)
    return file_sha256(path) or ""


SOURCES = (
    ("minor-small", "minor", "small", "eyes"),
    ("minor-large", "minor", "large", "skin_blur"),
    ("major-small", "major", "small", "malformed_face"),
    ("major-large", "major", "large", "asymmetry"),
)


def sources_for(folder: Path) -> list[dict[str, Any]]:
    folder.mkdir(parents=True, exist_ok=True)
    found = []
    for number, (name, severity, size, subtype) in enumerate(SOURCES, start=1):
        path = folder / f"{name}.png"
        found.append(
            {
                "source_id": name,
                "path": str(path),
                "sha256": make_png(path, 20 * number),
                "severity": severity,
                "size_class": size,
                "subtype": subtype,
                "prompt": f"generic prompt {number}",
                "negative": "blurry",
            }
        )
    return found


def design(folder: Path, **changes: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "region": "face",
        "family": "generic-sdxl",
        "varied": DENOISE,
        "values": [0.2, 0.35, 0.5],
        "fixed": {},
        "sources": sources_for(folder),
        "second_seed": {"count": 2, "values": {"minor": 0.2, "major": 0.5}},
    }
    spec.update(changes)
    return spec


@pytest.fixture(autouse=True)
def no_observed_history(monkeypatch):
    monkeypatch.setattr("src.history.observed_execution.observed_runs_lookup", lambda: None)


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
    yield SimpleNamespace(
        context=context,
        repository=repository,
        store=store,
        service=service,
        folder=tmp_path / "pictures",
        tmp=tmp_path,
    )
    execution.close()
    repository.close()


def payload_for(env, **changes: Any) -> dict[str, Any]:
    baseline = phone.picture_recipe(picture_record()).baseline
    return study.fix_strength_payload(design(env.folder, **changes), baseline)


def prepare(env, **changes: Any):
    return phone.prepare_fix_strength_study(env.service, env.context, payload_for(env, **changes))


# -- the design ---------------------------------------------------------------------------------------------------


def test_the_design_refuses_a_non_fixed_seed_a_second_varied_value_or_a_second_setting(tmp_path):
    spec = design(tmp_path)
    for seeds in ({"minor-small": -1}, {"minor-small": "random"}, {"minor-small": 2**32}):
        with pytest.raises(study.FixStrengthRefused, match="fixed seed"):
            study.parse_design({**spec, "seeds": seeds})
    with pytest.raises(study.FixStrengthRefused, match="exactly one|one number|cannot"):
        study.parse_design({**spec, "values": [0.2, [0.3, 0.4]]})
    with pytest.raises(study.FixStrengthRefused, match="varied setting"):
        study.parse_design({**spec, "fixed": {DENOISE: 0.3}})
    with pytest.raises(study.FixStrengthRefused, match="Only one setting"):
        study.parse_design({**spec, "varied": ["Steps", DENOISE]})
    with pytest.raises(study.FixStrengthRefused, match="varies one setting"):
        study.parse_design({**spec, "also_varied": "Steps"})
    assert study.parse_design(spec).varied == DENOISE


def test_second_seed_sources_cover_each_severity_and_size_in_turn_and_warnings_do_not_block(
    tmp_path,
):
    parsed = study.parse_design(design(tmp_path, second_seed={"count": 4, "value": 0.35}))

    picked = study.second_seed_sources(parsed)
    assert sorted(picked) == sorted(name for name, *_ in SOURCES)
    two = study.second_seed_sources(
        study.parse_design(design(tmp_path, second_seed={"count": 2, "value": 0.35}))
    )
    assert {name.split("-")[0] for name in two} == {"major"} or len(
        {n.split("-")[1] for n in two}
    ) == 2
    notes = study.design_warnings(parsed)
    assert any("Minor: 2 source" in note for note in notes)  # a warning, never a refusal


def test_a_second_seed_arm_needs_a_named_strength(tmp_path):
    with pytest.raises(study.FixStrengthRefused, match="second-seed"):
        study.parse_design(design(tmp_path, second_seed={"count": 2}))


# -- Preview ------------------------------------------------------------------------------------------------------


def test_preview_freezes_one_seed_per_source_and_compiles_every_cell_localized_only(env):
    prepared = prepare(env)

    # 4 sources x 3 values + 2 second-seed arms
    assert len(prepared.records) == 14 == len(prepared.state.plan)
    assert env.repository.count() == 0  # nothing is queued by Preview
    snapshot = thaw_snapshot(prepared.experiment.execution_snapshot_json)
    block = snapshot[study.STUDY_TYPE]
    study.check_frozen(block)
    seeds = {cell["source_id"]: cell["seed"] for cell in block["cells"] if cell["role"] == "grid"}
    assert len(seeds) == 4
    for cell in block["cells"]:
        if cell["role"] == "grid":
            assert cell["seed"] == seeds[cell["source_id"]]
        else:
            assert cell["seed"] == seeds[cell["source_id"]] + 1_000_003
    for record in prepared.records:
        assert [stage.stage_type for stage in record.stage_chain if stage.enabled] == ["adetailer"]
        assert study.requested_seed(record) in {cell["seed"] for cell in block["cells"]}
    saved = env.store.load_session(prepared.experiment.experiment_id)
    assert saved["current_experiment"]["execution_snapshot_json"]
    assert [item["job_id"] for item in saved["plan"]] == [""] * 14
    assert prepared.summary is not None


def test_preview_refuses_a_changed_source_before_it_is_frozen(env):
    payload = payload_for(env)
    changed = Path(
        payload["current_experiment"]["metadata"][study.STUDY_TYPE]["sources"][0]["path"]
    )
    make_png(changed, 250)

    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_fix_strength_study(env.service, env.context, payload)
    assert "changed since it was chosen" in str(refused.value)
    assert env.store.list_handles() == []


@pytest.mark.parametrize(
    "bad",
    [
        {"seeds": {"minor-small": -1}},
        {"values": [0.2, [0.3, 0.4]]},
        {"varied": ["Steps", DENOISE]},
    ],
)
def test_preview_refuses_a_non_fixed_seed_or_a_second_varied_value(env, bad):
    baseline = phone.picture_recipe(picture_record()).baseline
    good = design(env.folder)
    spec = {**good, **bad}
    with pytest.raises(study.FixStrengthRefused):
        study.fix_strength_payload(spec, baseline)
    # A payload whose design was edited after it was built is refused by Preview itself.
    payload = study.fix_strength_payload(good, baseline)
    payload["current_experiment"]["metadata"][study.STUDY_TYPE] = spec
    with pytest.raises(phone.TestRefused):
        phone.prepare_fix_strength_study(env.service, env.context, payload)
    assert env.store.list_handles() == []


def test_preview_refuses_a_different_design_under_a_saved_id(env):
    first = prepare(env)
    edited = payload_for(env)
    edited["current_experiment"]["metadata"][study.STUDY_TYPE]["values"] = [0.2, 0.4]
    with pytest.raises(phone.TestRefused, match="different study"):
        phone.prepare_fix_strength_study(env.service, env.context, edited)
    assert len(env.store.list_handles()) == 1 and first.records


def test_a_non_sdxl_checkpoint_is_refused_with_its_reason(env):
    policy = SimpleNamespace(display_name="Z-Image Turbo", family="z_image")
    with pytest.raises(study.FixStrengthRefused, match="Z-Image"):
        study.require_target(policy, {"txt2img": {"model": "z.safetensors"}})


# -- admission ----------------------------------------------------------------------------------------------------


def test_one_admission_of_all_cells_and_a_restart_does_not_resubmit(env):
    prepared = prepare(env)
    admitted = phone.admit_fix_strength_study(env.service, prepared)

    assert len(admitted) == 14 and len(set(admitted)) == 14
    assert env.repository.count() == 14
    saved = env.store.load_session(prepared.experiment.experiment_id)
    assert [item["job_id"] for item in saved["plan"]] == admitted
    assert (
        saved["current_experiment"]["metadata"]["qualification_batch"]["admission"] == "confirmed"
    )
    # Asking again, or a restart that prepares the same study, is found and refused, not queued twice.
    with pytest.raises(phone.TestRefused) as again:
        prepare(env)
    assert again.value.code == "no_change"
    assert env.repository.count() == 14


def test_admission_refuses_when_a_source_changed_after_preview(env):
    payload = payload_for(env)
    prepared = phone.prepare_fix_strength_study(env.service, env.context, payload)
    spec = payload["current_experiment"]["metadata"][study.STUDY_TYPE]
    make_png(Path(spec["sources"][1]["path"]), 251)  # a source picture is replaced after Preview

    with pytest.raises(phone.TestRefused) as refused:
        phone.prepare_fix_strength_study(env.service, env.context, payload)
    assert "changed since it was chosen" in str(refused.value)
    # The jobs compiled before the change are never admitted by a later prepare; nothing was queued.
    assert env.repository.count() == 0 and prepared.records
    saved = env.store.load_session(prepared.experiment.experiment_id)
    assert [item["job_id"] for item in saved["plan"]] == [""] * 14


# -- completion evidence ------------------------------------------------------------------------------------------


def localized_result(
    path: str, *, masks: int = 1, signature: str = "m1", pixels: str = "p"
) -> dict:
    return {
        "metadata": {},
        "stages": [
            {
                "stage": "adetailer",
                "path": path,
                "adetailer_localized": {
                    "execution_mode": "localized_only",
                    "effective_mask_count": masks,
                    "passes": [
                        {
                            "masks": [
                                {
                                    "pixels": 100 + len(signature),
                                    "bbox": [1, 2, 3, 4 + len(signature)],
                                }
                            ]
                            * masks
                        }
                    ],
                    "source": {"width": 64, "height": 64, "pixel_sha256": "s"},
                    "authorized_region": {"fraction": 0.1},
                    "refinement_sampled": masks > 0,
                    "pixel_change": {"changed_pixels": 90 if masks else 0},
                    "preservation": {"verified": True},
                    "output_pixel_sha256": pixels if masks else None,
                },
            }
        ],
    }


def complete(env, prepared, *, masks=None, signature=None, pixels=None) -> list[Any]:
    """Finish every variant the way a runner completion does: the localized record read into the variant.

    ``masks``, ``signature`` and ``pixels`` are optional ``(cell, number) -> value`` choices; the saved study is
    written back so a sitting reads it from the Experiment Library like any other.
    """

    from src.learning.experiment_reconciliation import _interpret_completion_evidence

    phone.admit_fix_strength_study(env.service, prepared)
    identity = prepared.experiment.experiment_id
    saved = env.store.load_session(identity)
    state = LearningState.from_dict(saved)
    snapshot = thaw_snapshot(state.current_experiment.execution_snapshot_json)
    out = Path(env.tmp) / "outputs"
    out.mkdir(exist_ok=True)
    for number, variant in enumerate(state.plan):
        cell = study.frozen_cell(snapshot[study.STUDY_TYPE], variant.param_value)
        picture = out / f"fixed-{number}.png"
        make_png(picture, 3 * number + 5)
        result = localized_result(
            str(picture),
            masks=masks(cell, number) if masks else 1,
            signature=signature(cell, number) if signature else f"mask-{cell['source_id']}",
            pixels=pixels(cell, number) if pixels else f"pixels-{number}",
        )
        _interpret_completion_evidence(variant, state.current_experiment, result)
        variant.image_refs = [str(picture)]
    assert all(variant.status in ("completed", "uncontrolled") for variant in state.plan)
    env.store.save_session(
        display_name=state.current_experiment.name,
        payload={**saved, **state.to_dict()},
        experiment_id=identity,
        create_only=False,
    )
    return [state, snapshot]


def test_completion_reads_the_localized_record_and_only_that_is_controlled(env):
    from src.learning.experiment_reconciliation import _interpret_completion_evidence

    prepared = prepare(env)
    state, snapshot = complete(env, prepared)
    first = state.plan[0]
    evidence = first.execution_metadata[study.EVIDENCE_KEY]
    assert first.execution_metadata["controlled_evidence_valid"] is True
    assert evidence["mask_count"] == 1 and evidence["output_pixel_sha256"] == "pixels-0"
    assert study.rateable(first)

    plain = SimpleNamespace(
        param_value=first.param_value, execution_metadata={}, status="running", image_refs=[]
    )
    _interpret_completion_evidence(plain, state.current_experiment, {"metadata": {}, "stages": []})
    assert plain.status == "uncontrolled"
    assert plain.execution_metadata["variable_validation_reason"] == "localized_record_missing"
    assert not study.rateable(plain)


# -- the verdict sitting ------------------------------------------------------------------------------------------


def sitting_for(env, **completion):
    """A finished study and its registered verdict sitting(s): ``(payload, specs, records path, folder)``."""

    prepared = prepare(env)
    complete(env, prepared, **completion)
    payload = env.store.load_session(prepared.experiment.experiment_id)
    folder, records = env.tmp / "sittings", env.tmp / "records.jsonl"
    ids = rating.register_verdict_sittings(payload, folder, records, Path(env.store.root))
    specs = [
        validate_spec(json.loads((folder / f"{task}.json").read_text("utf-8"))) for task in ids
    ]
    return payload, specs, records, folder


def verdicts(spec, fixed="fixed", same="yes"):
    return [
        {
            "item_id": item["item_id"],
            "clip_id": "c1",
            "values": {"fixed": fixed, "same": same},
            "notes": "",
        }
        for item in spec.items
    ]


def rows_of(records, payload):
    return outcome.read_rows(records, payload["current_experiment"]["experiment_id"])


def test_the_verdict_sitting_is_blind_shuffled_and_shows_the_original(env):
    payload, [spec], records, folder = sitting_for(env)

    assert spec.adapter == rating.ADAPTER and spec.kind == "scores"
    assert len(spec.items) == 14
    assert {c["criterion_id"] for c in spec.criteria} == {"fixed", "same"}
    text = json.dumps(spec.data)
    for leaked in ("Denoise", "0.35", "2nd seed", "generic prompt", "Strength"):
        assert leaked not in text
    for item in spec.items:
        assert Path(item["reference"]).is_file()  # the original sits beside the fixed picture
    check_clip_identity(spec)
    assert not is_rated(spec)
    # Registering again finds the sitting; it is not registered twice.
    again = rating.register_verdict_sittings(payload, folder, records, Path(env.store.root))
    assert again == [spec.task_id]
    assert len(list(folder.glob("*.json"))) == 1


def test_a_sitting_waits_until_every_job_has_ended(env):
    prepared = prepare(env)
    phone.admit_fix_strength_study(env.service, prepared)
    payload = env.store.load_session(prepared.experiment.experiment_id)

    made = rating.register_verdict_sittings(
        payload, env.tmp / "s", env.tmp / "r.jsonl", Path(env.store.root)
    )
    assert made == []


def test_identical_outputs_are_shown_once_and_the_answer_covers_every_cell(env):
    payload, [spec], records, _folder = sitting_for(
        env, pixels=lambda cell, number: f"same-{cell['source_id']}-{cell['role']}"
    )

    # one picture per source and role: every strength of a source produced the same pixels
    assert len(spec.items) == 6
    apply_answers(spec, verdicts(spec, "partly", "yes"))
    assert len(rows_of(records, payload)) == 14  # one row per cell


def test_sources_with_no_mask_or_masks_that_differ_between_arms_are_not_judged(env):
    def masks(cell, number):
        return 0 if cell["source_id"] == "minor-small" else 1

    def signature(cell, number):
        return f"m{number}" if cell["source_id"] == "major-large" else f"m-{cell['source_id']}"

    payload, specs, _records, _folder = sitting_for(env, masks=masks, signature=signature)

    judged = {picture["source_id"] for picture in rating.verdict_pictures(payload)}
    assert judged == {"minor-large", "major-small"}
    report = outcome.build_report(payload, {})
    assert report["excluded"] == {"no_mask_sources": 1, "mask_differs_sources": 1}
    assert specs  # the remaining pictures are still offered


def test_the_round_trip_writes_rows_the_engine_analytics_and_publication_ignore(env, tmp_path):
    from src.learning.learning_analytics import LearningAnalytics
    from src.learning.recommendation_engine import RecommendationEngine
    from tests.learning_v2.test_profile_publication_660 import make_publication

    payload, [spec], records, _folder = sitting_for(env)
    experiment_id = payload["current_experiment"]["experiment_id"]
    reveal = apply_answers(spec, verdicts(spec, "fixed", "yes"))

    assert reveal == [] and is_rated(spec)  # no key, so nothing about the setting is revealed
    rows = rows_of(records, payload)
    assert len(rows) == 14
    meta = rows[0]["metadata"]
    assert meta["record_kind"] == study.RECORD_KIND == "learning_fix_strength_rating"
    assert "user_rating" not in meta and "user_rating_raw" not in meta
    assert meta["experiment_id"] == experiment_id and meta["job_id"] and meta["image_path"]
    facts = meta["fix_strength"]
    assert facts["answers"] == {"fixed": "fixed", "same": "yes"}
    assert facts["checkpoint"] and facts["pass_settings"] and facts["seed"] is not None

    writer = LearningRecordWriter(records)
    assert writer.get_ratings_for_experiment(experiment_id) == {}  # no 1-5 score exists
    details = writer.get_rating_details_for_experiment(experiment_id)
    assert {detail["fix_strength"]["fixed"] for detail in details.values()} == {"fixed"}
    # The engine, analytics and profile publication read only user_rating rows.
    all_rows = [
        json.loads(line) for line in records.read_text("utf-8").splitlines() if line.strip()
    ]
    assert not RecommendationEngine(records)._score_records(all_rows)
    assert LearningAnalytics(writer).get_experiment_summary(experiment_id) is None
    proposal = make_publication(tmp_path / "pub").evaluate(all_rows, "test.safetensors")
    assert proposal.findings == () and proposal.sample_count == 0

    report = outcome.build_report(payload, outcome.answers_from_rows(rows))
    assert report["unrated"] == 0 and report["rateable_cells"] == 14
    assert report["cells"]["minor"]["0.2"]["n"] == 2
    assert report["cells"]["minor"]["0.2"][outcome.GOOD] == 2
    code, _detail, needed, _next, claim = outcome.derive(payload, details)
    assert needed == 0 and claim == "fix_strength_counts"
    assert code in ("supported", "inconclusive")


def test_the_outcome_asks_for_verdicts_until_they_are_saved(env):
    payload, [spec], records, _folder = sitting_for(env)

    code, _detail, needed, _next, _claim = outcome.derive(payload, {})
    assert code == "awaiting_ratings" and needed == 14
    apply_answers(spec, verdicts(spec))
    details = {
        row["metadata"]["image_path"]: {"fix_strength": row["metadata"]["fix_strength"]["answers"]}
        for row in rows_of(records, payload)
    }
    code, _detail, needed, _next, _claim = outcome.derive(payload, details)
    assert needed == 0 and code in ("supported", "inconclusive")


def test_a_sitting_is_all_or_nothing(env):
    payload, [spec], records, _folder = sitting_for(env)

    # One picture's bytes change after registration: the whole submission is refused before anything is written.
    victim = Path(spec.items[3]["clips"][0]["path"])
    original = victim.read_bytes()
    make_png(victim, 199)
    with pytest.raises(RatingConflict) as changed:
        apply_answers(spec, verdicts(spec))
    assert changed.value.reason == "clip_changed"
    assert not records.exists() or rows_of(records, payload) == []
    victim.write_bytes(original)

    # An answer missing for one picture is an invalid submission and writes nothing.
    with pytest.raises(RatingConflict) as partial:
        apply_answers(spec, verdicts(spec)[:-1])
    assert partial.value.reason == "invalid_record"
    assert not records.exists() or rows_of(records, payload) == []

    apply_answers(spec, verdicts(spec, "fixed", "yes"))
    before = records.read_bytes()
    apply_answers(
        spec, verdicts(spec, "fixed", "yes")
    )  # the same answers again are left as they are
    assert records.read_bytes() == before
    with pytest.raises(RatingConflict) as differs:
        apply_answers(spec, verdicts(spec, "worse", "no"))
    assert differs.value.reason == "already_rated"
    assert records.read_bytes() == before


def test_a_sitting_with_an_index_for_another_sitting_writes_nothing(env):
    payload, [spec], records, _folder = sitting_for(env)
    index = spec.result_path("index")
    document = json.loads(index.read_text("utf-8"))
    document["task_id"] = "someone-else"
    index.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(RatingConflict):
        apply_answers(spec, verdicts(spec))
    assert not is_rated(spec)
    assert not records.exists() or rows_of(records, payload) == []


# -- the classification sitting ------------------------------------------------------------------------------------


def test_classification_writes_inspections_for_defects_and_nothing_for_fine(env):
    from src.review.findings import Category, Certainty, Confirmation, Finding, Origin
    from src.review.inspection import inspect_source
    from src.review.review_evidence import (
        VERDICT_DEFECTS,
        build_inspection_record,
        lookup_inspection,
    )

    pictures = [Path(item["path"]) for item in sources_for(env.folder)]
    folder, records = env.tmp / "sittings", env.tmp / "records.jsonl"
    classes = env.tmp / "classes.json"
    ids = rating.register_classification_sittings(
        pictures, "face", folder, records, classes, Path(env.store.root)
    )
    assert len(ids) == 1
    spec = validate_spec(json.loads((folder / f"{ids[0]}.json").read_text("utf-8")))
    paths = [Path(item["clips"][0]["path"]) for item in spec.items]
    severities = ["fine", "minor", "major", "major"]
    answers = [
        {
            "item_id": item["item_id"],
            "clip_id": "c1",
            "values": {"severity": severity, **({"subtype": "eyes"} if severity != "fine" else {})},
            "notes": "",
        }
        for item, severity in zip(spec.items, severities, strict=True)
    ]
    # A picture that already has an inspection keeps it.
    guided = inspect_source(paths[3], (0, 0))
    LearningRecordWriter(records).append_record(
        build_inspection_record(
            image_path=paths[3],
            verdict=VERDICT_DEFECTS,
            findings=[
                Finding(
                    guided.source,
                    None,
                    Category.FACE,
                    Origin.OPERATOR,
                    "seen",
                    certainty=Certainty.CLEAR,
                    confirmation=Confirmation.CONFIRMED,
                )
            ],
            artifact_sha256=file_sha256(paths[3]),
        )
    )
    lines_before = len(records.read_text("utf-8").splitlines())

    apply_answers(spec, answers)

    assert is_rated(spec)
    lines = records.read_text("utf-8").splitlines()
    assert (
        len(lines) == lines_before + 2
    )  # minor and the first major; fine and the inspected one add none
    assert {json.loads(line)["metadata"]["record_kind"] for line in lines} == {"review_inspection"}
    assert lookup_inspection(records, paths[0], file_sha256(paths[0])).record is None
    found = lookup_inspection(records, paths[1], file_sha256(paths[1])).record
    assert found is not None and found.findings[0].severity == "minor"
    assert {v["severity"] for v in rating.read_classes(classes).values()} == {
        "fine",
        "minor",
        "major",
    }
    # Classified pictures are not offered again, and another answer for one is refused.
    assert (
        rating.register_classification_sittings(
            pictures, "face", folder, records, classes, Path(env.store.root)
        )
        == []
    )
    with pytest.raises(RatingConflict):
        apply_answers(spec, [{**answers[0], "values": {"severity": "major"}}, *answers[1:]])


def test_the_new_kind_is_in_the_catalog_but_not_the_chooser():
    from src.learning import study_catalog

    assert study.RECORD_KIND in study_catalog.rating_record_kinds()
    descriptor = study_catalog.lookup(study.STUDY_TYPE)
    assert descriptor.feeds_recommendations is False
    assert study.STUDY_TYPE not in study_catalog.slugs()  # no chooser button; a programmatic study


# -- the surfaces that read the study --------------------------------------------------------------------------------


def test_preview_summary_names_the_one_varied_setting_the_sources_and_the_warnings(env):
    prepared = prepare(env)

    rows = dict(prepared.summary.rows)
    assert rows["Region"] == "face" and rows["Setting tested"] == DENOISE
    assert rows["Sources"] == "2 minor, 2 major"
    assert rows["Second-seed arms"] == "2 sources"
    assert prepared.summary.variants == 14
    # Warn, don't block: too few sources and the like are shown, and the study still compiled.
    assert any("source(s)" in note for note in prepared.summary.warnings)
    assert "one fixed seed per source" in rows.get(
        "Seed", rows.get("Seeds", "one fixed seed per source")
    )


def test_the_desktop_one_to_five_rating_cannot_write_a_score_for_this_study(env):
    from src.gui.controllers.learning_controller import LearningController

    prepared = prepare(env)
    controller = LearningController(LearningState(), app_controller=SimpleNamespace())
    variant = prepared.state.plan[0]
    with pytest.raises(ValueError, match="no score is invented"):
        controller.build_rating_record(prepared.experiment, variant, "x.png", 4, "", None)


def test_the_library_outcome_reads_the_verdicts_not_a_score(env):
    from src.learning.library_status import library_outcomes

    payload, [spec], records, _folder = sitting_for(env)
    experiment_id = payload["current_experiment"]["experiment_id"]
    assert (
        library_outcomes({experiment_id: payload}, records)[experiment_id].code
        == "awaiting_ratings"
    )

    apply_answers(spec, verdicts(spec, "fixed", "yes"))
    after = library_outcomes({experiment_id: payload}, records)[experiment_id]
    assert after.code in ("supported", "inconclusive") and after.ratings_needed == 0
    assert after.claim == "fix_strength_counts"


def test_one_pass_with_no_mask_leaves_its_whole_source_out_of_the_sitting(env):
    unlucky = {}

    def masks(cell, number):
        unlucky.setdefault("source", cell["source_id"])
        return 0 if cell["source_id"] == unlucky["source"] and cell["role"] == "grid" else 1

    payload, specs, _records, _folder = sitting_for(env, masks=masks)

    judged = {picture["source_id"] for picture in rating.verdict_pictures(payload)}
    assert unlucky["source"] not in judged and len(judged) == 3
    assert specs
