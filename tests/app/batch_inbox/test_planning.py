"""IG-3 planning: intents go through the existing builders; records get deterministic ids and the inbox descriptor."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.batch_inbox import BatchRejected, RejectReason, parse_batch_bytes
from src.app.batch_inbox.planning import (
    EvalSuiteRunPlanner,
    ImageRecipePlanner,
    VideoWorkflowPlanner,
    batch_header,
    declared_warnings,
    eval_run_id,
    filter_suite,
    inbox_job_id,
    missing_workflow_models,
    plan_batch,
    video_form,
    workflow_asset_kinds,
)
from src.app.batch_inbox.schema import (
    INTENT_EVAL_SUITE_RUN,
    INTENT_IMAGE_RECIPE,
    INTENT_VIDEO_WORKFLOW,
)
from src.app.batch_inbox.service import is_reprocess
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.policy_warnings import (
    SURFACE_BATCH_INBOX,
    PolicyWarning,
    accepted_warning_records,
    pending_warnings,
    with_pending_warnings,
)
from src.queue.batch_membership import VERSIONED_DESCRIPTOR_KEY
from src.video.workflow_registry import build_default_workflow_registry

EXPERIMENTAL = PolicyWarning(
    code="experimental_workflow", subject="wan22_animate_v1", title="Experimental", why="new"
)


def njr(prompt: str = "a lighthouse", warnings: tuple[PolicyWarning, ...] = ()) -> Any:
    record = build_cli_njr(
        prompt=prompt,
        config={"txt2img": {"model": "model-a.safetensors", "steps": 4, "seed": 1}},
        batch_size=1,
    )
    return with_pending_warnings(record, warnings) if warnings else record


class ListPlanner:
    def __init__(self, *records: Any) -> None:
        self.records = records

    def plan(self, batch: Any, index: int, intent: Any) -> list[Any]:
        return list(self.records)


def parsed(inbox: Any, **changes: Any) -> Any:
    return parse_batch_bytes(inbox.encode(inbox.batch(**changes)), source_roots=[inbox.root])


# -- plan_batch -----------------------------------------------------------------------------------------------------


def test_plan_batch_stamps_ids_descriptor_and_drops_foreign_batch_identities(inbox) -> None:
    batch = parsed(inbox)
    plan = plan_batch(batch, {INTENT_VIDEO_WORKFLOW: ListPlanner(njr("a"), njr("b"))})

    assert plan.job_ids == tuple(inbox_job_id(batch.batch_id, batch.digest, 0, n) for n in (0, 1))
    first = plan.jobs[0].record
    assert first.job_id == plan.job_ids[0]
    descriptor = first.provenance.metadata[VERSIONED_DESCRIPTOR_KEY]
    assert descriptor["batch_kind"] == "inbox"
    assert descriptor["source_index"] == 0 and descriptor["source_count"] == 1
    assert descriptor["reason"] == batch.reason
    assert "review_batch" not in first.provenance.metadata
    assert plan.needs_ok == () and plan.warnings == ()
    # The same file plans the same ids again (restart).
    again = plan_batch(batch, {INTENT_VIDEO_WORKFLOW: ListPlanner(njr("a"), njr("b"))})
    assert again.job_ids == plan.job_ids


def test_a_warning_raised_under_a_standing_rule_needs_the_owner_ok(inbox) -> None:
    batch = parsed(inbox)  # standing_idle_gpu: the file's accepted_warnings do not count (OD-5)
    assert declared_warnings(batch) == frozenset()

    plan = plan_batch(batch, {INTENT_VIDEO_WORKFLOW: ListPlanner(njr(warnings=(EXPERIMENTAL,)))})

    assert plan.needs_ok == ("experimental_workflow",)
    approved = plan_batch(
        batch,
        {INTENT_VIDEO_WORKFLOW: ListPlanner(njr(warnings=(EXPERIMENTAL,)))},
        approved=["experimental_workflow"],
    )
    assert approved.needs_ok == ()


def test_an_owner_plan_declaration_accepts_the_warning_on_the_batch_surface(inbox) -> None:
    batch = parsed(inbox, authorization={"kind": "owner_plan", "reference": "plan 2026-12-09"})

    plan = plan_batch(batch, {INTENT_VIDEO_WORKFLOW: ListPlanner(njr(warnings=(EXPERIMENTAL,)))})

    assert plan.needs_ok == ()
    record = plan.jobs[0].record
    assert pending_warnings(record) == () or all(
        item["surface"] == SURFACE_BATCH_INBOX
        for item in accepted_warning_records(record.extra_metadata)
    )
    accepted = accepted_warning_records(record.extra_metadata)
    assert [(item["code"], item["surface"]) for item in accepted] == [
        ("experimental_workflow", SURFACE_BATCH_INBOX)
    ]


def test_an_unknown_kind_or_an_empty_plan_is_refused(inbox) -> None:
    batch = parsed(inbox)
    with pytest.raises(BatchRejected) as unknown:
        plan_batch(batch, {})
    assert unknown.value.reason is RejectReason.INTENT_KIND_UNKNOWN
    with pytest.raises(BatchRejected) as empty:
        plan_batch(batch, {INTENT_VIDEO_WORKFLOW: ListPlanner()})
    assert empty.value.reason is RejectReason.PLANNING_FAILED
    assert empty.value.intent_index == 0


def test_batch_header_freezes_what_history_explains(inbox) -> None:
    batch = parsed(inbox)
    assert batch_header(batch) == {
        "label": "LIM-VIDEO re-run",
        "reason": "limit test, Animate 1.3.0 at 121 frames",
        "review": "rating",
        "authorization": "owner rule 2026-12-07",
        "digest": batch.digest,
    }


# -- video_workflow -------------------------------------------------------------------------------------------------


class FakeVideoBuilder:
    def __init__(self, files: dict[str, dict[str, str]]) -> None:
        self.spec = SimpleNamespace(
            workflow_id="wan22_animate_v1",
            workflow_version="1.3.0",
            backend_defaults={"asset_integrity": {"files": files}},
        )
        self.forms: list[dict[str, Any]] = []
        self.frozen: list[Path] = []

    def spec_for(self, form: dict[str, Any]) -> Any:
        self.forms.append(form)
        return self.spec

    def freeze_inputs(self, source: Path, form: dict[str, Any]) -> Path:
        self.frozen.append(source)
        return source

    def build_job(self, form: dict[str, Any], frozen: Path) -> Any:
        return SimpleNamespace(njr=njr(prompt=str(frozen)))


def test_video_form_maps_batch_fields_to_the_workflow_form(inbox) -> None:
    batch = parsed(
        inbox,
        intents=[inbox.video(fields={"frames": 121, "smooth": True, "mid_anchor_paths": []})],
    )
    form = video_form(batch.intents[0])
    assert form["frame_count"] == 121
    assert form["interpolation"] == {"enabled": True}
    assert form["mid_anchor_paths"] == []
    assert form["experimental_opt_in"] is True
    assert form["warning_surface"] == SURFACE_BATCH_INBOX
    assert "priority" not in form


def test_the_video_planner_builds_one_clip_per_source(inbox, tmp_path) -> None:
    (tmp_path / "wan.safetensors").write_bytes(b"w")
    builder = FakeVideoBuilder({"wan.safetensors": {"folder": "diffusion_models"}})
    planner = VideoWorkflowPlanner(
        builder, model_folders=lambda spec: {"diffusion_models": [tmp_path]}
    )
    batch = parsed(inbox)

    records = planner.plan(batch, 0, batch.intents[0])

    assert len(records) == 1 and builder.frozen == [inbox.source]
    assert workflow_asset_kinds(builder.spec) == ("diffusion_models",)


def test_a_missing_workflow_model_is_model_missing_and_nothing_is_fetched(inbox, tmp_path) -> None:
    models = tmp_path / "models"
    models.mkdir()
    builder = FakeVideoBuilder({"wan.safetensors": {"folder": "diffusion_models"}})
    planner = VideoWorkflowPlanner(
        builder, model_folders=lambda spec: {"diffusion_models": [models]}
    )
    batch = parsed(inbox)

    with pytest.raises(BatchRejected) as refused:
        planner.plan(batch, 0, batch.intents[0])

    assert refused.value.reason is RejectReason.MODEL_MISSING
    assert "nothing is downloaded" in refused.value.detail
    assert builder.frozen == []  # refused before any input was frozen
    assert list(models.iterdir()) == []
    assert missing_workflow_models(builder.spec, {}) == (
        "wan.safetensors (models/diffusion_models)",
    )


def test_unknown_model_folders_skip_the_presence_check(inbox) -> None:
    builder = FakeVideoBuilder({"wan.safetensors": {"folder": "diffusion_models"}})
    batch = parsed(inbox)
    assert (
        len(
            VideoWorkflowPlanner(builder, model_folders=lambda spec: None).plan(
                batch, 0, batch.intents[0]
            )
        )
        == 1
    )


def _declaring(*files: str, required: bool = True) -> FakeVideoBuilder:
    builder = FakeVideoBuilder({})
    builder.spec.dependency_specs = tuple(
        SimpleNamespace(dependency_kind="model_file", locator=name, required=required)
        for name in files
    )
    return builder


def test_a_declared_model_file_is_named_when_no_folder_holds_it(inbox, tmp_path) -> None:
    models = tmp_path / "vae"
    models.mkdir()
    (models / "here.safetensors").write_bytes(b"h")
    builder = _declaring("here.safetensors", "gone.safetensors")
    planner = VideoWorkflowPlanner(builder, model_folders=lambda spec: {"vae": [models]})
    batch = parsed(inbox)

    with pytest.raises(BatchRejected) as refused:
        planner.plan(batch, 0, batch.intents[0])

    assert refused.value.reason is RejectReason.MODEL_MISSING
    assert "gone.safetensors" in refused.value.detail
    assert "here.safetensors" not in refused.value.detail
    assert "loras" in workflow_asset_kinds(builder.spec)


def _unreadable(spec: Any) -> Any:
    raise ValueError("Managed Comfy source directory is unknown")


@pytest.mark.parametrize(
    ("builder", "folders", "said"),
    [
        (_declaring("a.safetensors", required=False), lambda spec: {}, "declares no model files"),
        (_declaring("a.safetensors"), _unreadable, "was not checked"),
        (_declaring("a.safetensors"), lambda spec: None, "were not checked"),
    ],
)
def test_a_workflow_whose_files_cannot_be_known_is_let_through_and_says_so(
    inbox, caplog, builder, folders, said
) -> None:
    batch = parsed(inbox)

    records = VideoWorkflowPlanner(builder, model_folders=folders).plan(batch, 0, batch.intents[0])

    assert len(records) == 1
    assert said in caplog.text


@pytest.mark.parametrize(
    ("loader", "right", "wrong"),
    [("UNETLoader.unet_name", "diffusion_models", "loras"), ("VAELoader.vae_name", "vae", "loras")],
)
def test_a_file_in_another_model_folder_than_its_loader_reads_is_named(
    inbox, tmp_path, loader, right, wrong
) -> None:
    folders = {kind: [tmp_path / kind] for kind in (right, wrong)}
    for roots in folders.values():
        roots[0].mkdir()
    (folders[wrong][0] / "a.safetensors").write_bytes(b"a")
    builder = _declaring("a.safetensors")
    builder.spec.dependency_specs[0].version_hint = loader
    planner = VideoWorkflowPlanner(builder, model_folders=lambda spec: folders)
    batch = parsed(inbox)

    with pytest.raises(BatchRejected) as refused:
        planner.plan(batch, 0, batch.intents[0])

    assert f"a.safetensors (models/{right}) - it lies in another model folder" in (
        refused.value.detail
    )
    (folders[right][0] / "a.safetensors").write_bytes(b"a")
    assert missing_workflow_models(builder.spec, folders) == ()


def test_the_folder_of_every_declared_model_file_of_every_workflow_is_known() -> None:
    registry = build_default_workflow_registry()
    for workflow_id in registry.list_workflow_ids():
        for version in registry.list_versions(workflow_id):
            spec = registry.get(workflow_id, version, allow_experimental=True)
            for note in missing_workflow_models(spec, {}):
                assert "(models/" in note, (workflow_id, version, note)


def test_every_registered_video_workflow_declares_files_to_check() -> None:
    registry = build_default_workflow_registry()
    for workflow_id in registry.list_workflow_ids():
        version = registry.list_versions(workflow_id)[-1]
        spec = registry.get(workflow_id, version, allow_experimental=True)
        assert missing_workflow_models(spec, {}), workflow_id


# -- eval_suite_run -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Suite:
    sha256: str
    cases: tuple[Any, ...]
    arms: tuple[Any, ...]


@dataclass(frozen=True)
class Job:
    job_id: str
    njr: Any


@dataclass(frozen=True)
class Plan:
    eligible: bool
    jobs: tuple[Job, ...]
    errors: tuple[str, ...] = ()
    run_id: str = "panel"


SUITE = Suite(
    sha256="a" * 64,
    cases=(SimpleNamespace(case_id="c1"), SimpleNamespace(case_id="c2")),
    arms=(SimpleNamespace(arm_id="x"), SimpleNamespace(arm_id="y")),
)


def eval_batch(inbox: Any, **intent: Any) -> Any:
    return parsed(inbox, intents=[inbox.eval_suite(**intent)])


def test_filter_suite_keeps_named_cases_and_arms_and_refuses_unknown_ones() -> None:
    kept = filter_suite(SUITE, ["c2"], [])
    assert [c.case_id for c in kept.cases] == ["c2"] and len(kept.arms) == 2
    with pytest.raises(ValueError):
        filter_suite(SUITE, ["nope"], [])


def test_the_eval_planner_writes_a_manifest_with_the_inbox_ids(inbox) -> None:
    batch = eval_batch(inbox, cases=["c1"])
    seen: list[Any] = []
    manifests: list[Any] = []

    def plan_suite(suite: Any) -> Plan:
        seen.append(suite)
        return Plan(eligible=True, jobs=(Job("panel-1", njr("one")), Job("panel-2", njr("two"))))

    planner = EvalSuiteRunPlanner(
        plan_suite,
        load_suite=lambda path: SUITE,
        manifest_sink=lambda plan, job_ids: manifests.append((plan, job_ids)),
    )
    records = planner.plan(batch, 0, batch.intents[0])

    assert len(records) == 2 and [c.case_id for c in seen[0].cases] == ["c1"]
    ((manifest, job_ids),) = manifests
    assert manifest.run_id == eval_run_id(batch.batch_id, 0) == f"inbox_{batch.batch_id}_0"
    expected = tuple(inbox_job_id(batch.batch_id, batch.digest, 0, n) for n in (0, 1))
    assert job_ids == expected


def test_a_changed_suite_or_an_ineligible_plan_refuses(inbox) -> None:
    batch = eval_batch(inbox)
    changed = EvalSuiteRunPlanner(
        lambda suite: Plan(True, ()), load_suite=lambda path: Suite("b" * 64, (), ())
    )
    with pytest.raises(ValueError, match="changed"):
        changed.plan(batch, 0, batch.intents[0])
    ineligible = EvalSuiteRunPlanner(
        lambda suite: Plan(False, (), errors=("licence not attested",)),
        load_suite=lambda path: SUITE,
    )
    with pytest.raises(ValueError, match="licence"):
        ineligible.plan(batch, 0, batch.intents[0])


# -- image_recipe ---------------------------------------------------------------------------------------------------


def profile(model: str = "juggernaut.safetensors", kind: str = "model") -> Any:
    return SimpleNamespace(
        model=SimpleNamespace(kind=kind, display_name=model, key="sdxl:juggernaut"),
        settings={
            "steps": 20,
            "width": 832,
            "height": 1216,
            "sampler_name": "DPM++ 2M",
            "other": 1,
        },
        phone_values={"denoise": 0.35},
    )


def recipe_batch(inbox: Any, **intent: Any) -> Any:
    return parsed(inbox, intents=[inbox.recipe(**intent)])


def test_a_recipe_becomes_one_txt2img_job_with_the_profile_settings(inbox) -> None:
    batch = recipe_batch(inbox, seed=7)
    asked: list[tuple[str, int]] = []

    def find(recipe: str, revision: int) -> Any:
        asked.append((recipe, revision))
        saved = profile()
        saved.phone_values = {}  # a denoise has no place in a new picture
        return saved

    planner = ImageRecipePlanner(find, lambda: ["juggernaut.safetensors"])
    (record,) = planner.plan(batch, 0, batch.intents[0])

    assert asked == [("Portrait", 2)]
    assert not is_reprocess(record)
    stage = record.stages[0] if getattr(record, "stages", None) else None
    assert stage is not None


def test_a_recipe_whose_model_is_not_installed_is_model_missing(inbox) -> None:
    batch = recipe_batch(inbox)
    planner = ImageRecipePlanner(
        lambda r, v: profile("absent.safetensors"), lambda: ["other.safetensors"]
    )

    with pytest.raises(BatchRejected) as refused:
        planner.plan(batch, 0, batch.intents[0])

    assert refused.value.reason is RejectReason.MODEL_MISSING
    assert "nothing is downloaded" in refused.value.detail


def test_a_recipe_needs_a_known_profile_a_checkpoint_and_a_model_list(inbox) -> None:
    batch = recipe_batch(inbox)
    intent = batch.intents[0]
    with pytest.raises(ValueError, match="no recipe"):
        ImageRecipePlanner(lambda r, v: None, lambda: []).plan(batch, 0, intent)
    with pytest.raises(ValueError, match="checkpoint"):
        ImageRecipePlanner(lambda r, v: profile(kind="family"), lambda: []).plan(batch, 0, intent)
    with pytest.raises(ValueError, match="not known"):
        ImageRecipePlanner(lambda r, v: profile(), lambda: None).plan(batch, 0, intent)


def test_a_recipe_with_a_source_is_an_img2img_reprocess_job(inbox, tmp_path) -> None:
    batch = recipe_batch(inbox, source=str(inbox.source))
    planner = ImageRecipePlanner(
        lambda r, v: profile(), lambda: ["juggernaut.safetensors"], output_dir=lambda: str(tmp_path)
    )

    (record,) = planner.plan(batch, 0, batch.intents[0])

    assert is_reprocess(record)


def test_every_kind_has_a_distinct_planner_key() -> None:
    assert len({INTENT_EVAL_SUITE_RUN, INTENT_IMAGE_RECIPE, INTENT_VIDEO_WORKFLOW}) == 3


@pytest.mark.parametrize("asked_by", ["intent", "recipe"])
def test_a_batch_that_asks_for_the_face_pass_gets_it(inbox, asked_by) -> None:
    saved = profile()
    saved.phone_values = {"adetailer": True} if asked_by == "recipe" else {}
    batch = recipe_batch(inbox, **({"face_pass": True} if asked_by == "intent" else {}))
    planner = ImageRecipePlanner(lambda r, v: saved, lambda: ["juggernaut.safetensors"])

    (record,) = planner.plan(batch, 0, batch.intents[0])

    face = [stage for stage in record.stage_chain if stage.stage_type == "adetailer"]
    assert len(face) == 1
    assert face[0].extra["enable_hands_pass"] is False


def test_no_face_pass_unless_asked_and_none_over_a_source(inbox) -> None:
    saved = profile()
    saved.phone_values = {}
    batch = recipe_batch(inbox, face_pass=False)
    planner = ImageRecipePlanner(lambda r, v: saved, lambda: ["juggernaut.safetensors"])
    (record,) = planner.plan(batch, 0, batch.intents[0])
    assert [stage.stage_type for stage in record.stage_chain] == ["txt2img"]

    with pytest.raises(BatchRejected, match="new pictures"):
        recipe_batch(inbox, face_pass=True, source=str(inbox.source))


def test_a_saved_face_pass_over_a_source_is_refused_by_name(inbox, tmp_path) -> None:
    saved = profile()
    saved.phone_values = {"adetailer": True}
    batch = recipe_batch(inbox, source=str(inbox.source))
    planner = ImageRecipePlanner(
        lambda r, v: saved, lambda: ["juggernaut.safetensors"], output_dir=lambda: str(tmp_path)
    )

    with pytest.raises((BatchRejected, ValueError), match="adetailer"):
        planner.plan(batch, 0, batch.intents[0])
