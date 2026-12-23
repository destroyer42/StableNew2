"""VIDEO-ADAPT-130: reviewed video graphs compared as explicit experiments.

Synthetic pictures, fake Comfy history and a local fake queue run. No endpoint, model or GPU.
"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.controller.submission_policy_v26 import SubmissionPolicy
from src.controller.video_workflow_controller import VideoWorkflowController
from src.gui.view_contracts.video_experiment_contract import VideoExperimentSession
from src.queue.job_model import JobStatus
from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot
from src.video import workflow_graph_experiments as graphs
from src.video.video_workflow_experiment import ExperimentRefused
from src.video.workflow_catalog_comfy_048 import COMFY_048_PICKER_VERSIONS
from src.video.workflow_registry import (
    WorkflowRegistry,
    build_default_workflow_registry,
    latest_spec_per_workflow,
)
from tests.integration.test_pr_vid_120_neutral_video_queue import _build_stack
from tests.video.test_pr_vid_wan_324_frames_out import _FramesComfy
from tests.video.test_wan22_experimental_workflow import _backend

WORKFLOW = "wan22_ti2v_5b_i2v_v1"
BASE, DIRECT = "1.7.0", "1.9.0"
REVIEW = graphs.DIRECT_VIDEO_5B


def _registry():
    return build_default_workflow_registry()


def _base():
    return _registry().get(WORKFLOW, BASE)


def _export():
    return deepcopy(graphs.load_api_export(REVIEW))


def _form(**overrides):
    return {
        "workflow_id": WORKFLOW,
        "workflow_version": BASE,
        "prompt": "a slow turn",
        "negative_prompt": "blurry",
        "seed": "1219",
        "frame_count": 17,
        "interpolation": {"enabled": False},
        "experimental_opt_in": True,
        **overrides,
    }


def _source(tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGB", (768, 768), "navy").save(path)
    return path


class _Jobs:
    def __init__(self):
        self.calls = []

    def submit_njrs(self, njrs, _policy):
        self.calls.append(list(njrs))
        return [f"job-{index}" for index, _ in enumerate(njrs)]


def _desktop(tmp_path, service=None):
    service = service or _Jobs()
    app = SimpleNamespace(job_service=service, output_dir=str(tmp_path / "output"))
    return VideoWorkflowController(app_controller=app), service


def _preview(controller, tmp_path, **form):
    return controller.preview_experiment(
        source_image_path=_source(tmp_path),
        form_data=_form(**form),
        variable_name=graphs.GRAPH_VARIABLE,
        candidates=[DIRECT],
    )


def _edited(njr, edit):
    """The job rebuilt from its own JSON after ``edit`` changed every mapping in it."""

    payload = json.loads(json.dumps(njr.to_dict()))

    def walk(node):
        if isinstance(node, dict):
            edit(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    return type(njr).from_dict(payload)


# ---------------------------------------------------------------- registration


def test_the_reviewed_export_registers_one_new_experimental_revision():
    spec = _registry().get(WORKFLOW, DIRECT, allow_experimental=True)
    assert spec.is_experimental and spec.pinned_revision == f"catalog:{WORKFLOW}@{DIRECT}"
    assert spec.input_bindings == _base().input_bindings
    assert "output_policy" not in spec.backend_defaults
    # The baseline graph differs only in how the clip leaves the graph.
    base_graph = _base().backend_defaults["prompt_template"]
    graph = spec.backend_defaults["prompt_template"]
    changed = {key for key in {*base_graph, *graph} if base_graph.get(key) != graph.get(key)}
    assert changed == {"11", "12"}
    assert [graph[key]["class_type"] for key in ("11", "12")] == ["CreateVideo", "SaveVideo"]


def _set(node, port, value):
    return lambda export: export[node]["inputs"].__setitem__(port, value)


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (_set("11", "images", ["99", 0]), "missing node"),
        (_set("11", "images", ["10", 1]), "has no output 1"),
        (_set("11", "images", ["3", 0]), "needs IMAGE"),
        (_set("11", "images", ["10"]), "malformed link"),
        (_set("11", "images", ["10", True]), "malformed link"),
        (_set("11", "images", [10, 0]), "malformed link"),
        (_set("4", "model", ["4", 0]), "cyclic"),
        (_set("11", "images", "frames"), "needs a link"),
        (_set("1", "unet_name", "../other.safetensors"), "disallowed path"),
        (_set("1", "unet_name", "C:/models/other.safetensors"), "disallowed path"),
        (_set("1", "unet_name", "sub\\other.safetensors"), "disallowed path"),
        (_set("1", "unet_name", "//server/other.safetensors"), "disallowed path"),
        (_set("1", "unet_name", "https://host/x.safetensors"), "disallowed path"),
        (_set("7", "image", "../secret.png"), "disallowed path"),
        (_set("12", "filename_prefix", "../../escape"), "disallowed path"),
        (_set("1", "unet_name", "other.safetensors"), "not a reviewed file"),
        (_set("9", "extra", 1), "ports"),
        (lambda e: e["9"]["inputs"].pop("seed"), "ports"),
        (lambda e: e["12"].__setitem__("class_type", "ShellCommand"), "not allowed"),
        (lambda e: e.__setitem__("13", deepcopy(e["7"])), "disconnected"),
        (lambda e: e["9"].__setitem__("mode", 4), "unknown fields"),
        (_set("9", "steps", True), "needs a number"),
    ],
)
def test_a_graph_outside_the_review_is_refused_even_with_a_matching_hash(mutate, reason):
    export = _export()
    mutate(export)
    review = replace(REVIEW, api_sha256=graphs.canonical_sha256(export))
    with pytest.raises(graphs.GraphExperimentRefused, match=reason):
        graphs.build_graph_experiment_spec(_base(), review, export)


def test_registration_needs_the_reviewed_hash_baseline_and_exact_bindings():
    changed = _export()
    changed["9"]["inputs"]["steps"] = 21
    with pytest.raises(graphs.GraphExperimentRefused, match="does not match its reviewed hash"):
        graphs.build_graph_experiment_spec(_base(), REVIEW, changed)
    for bindings, reason in (
        ({k: v for k, v in REVIEW.bindings.items() if k != ("9", "seed")}, "seed"),
        ({**REVIEW.bindings, ("9", "seed"): "{{input.unknown}}"}, "undeclared"),
        ({**REVIEW.bindings, ("9", "nope"): "{{input.seed}}"}, "missing port"),
        ({**REVIEW.bindings, ("11", "images"): "{{input.seed}}"}, "missing port"),
    ):
        with pytest.raises(graphs.GraphExperimentRefused, match=reason):
            graphs.build_graph_experiment_spec(
                _base(), replace(REVIEW, bindings=bindings), _export()
            )
    with pytest.raises(graphs.GraphExperimentRefused, match="baseline"):
        graphs.build_graph_experiment_spec(_registry().get(WORKFLOW, "1.6.0"), REVIEW, _export())


def test_editor_json_is_inspection_data_and_never_registers():
    editor = {
        "nodes": [{"id": 58, "type": "SaveVideo"}, {"id": 1, "type": "UNETLoader"}],
        "links": [[1, 1, 0, 58, 0, "VIDEO"]],
        "version": 0.4,
    }
    assert graphs.inspect_editor_json(editor) == {
        "runnable": False,
        "node_types": ["SaveVideo", "UNETLoader"],
        "links": 1,
    }
    review = replace(REVIEW, api_sha256=graphs.canonical_sha256(editor))
    with pytest.raises(graphs.GraphExperimentRefused, match="editor JSON"):
        graphs.build_graph_experiment_spec(_base(), review, editor)


def test_no_picker_or_default_changes():
    registry = _registry()
    offered = registry.list_offerable_specs("comfy")
    without = [spec for spec in offered if spec.registry_key != (WORKFLOW, DIRECT)]
    assert len(without) == len(offered) - 1
    assert [s.registry_key for s in latest_spec_per_workflow(offered)] == [
        s.registry_key for s in latest_spec_per_workflow(without)
    ]
    assert COMFY_048_PICKER_VERSIONS.get(WORKFLOW) != DIRECT
    with pytest.raises(KeyError, match="opt-in"):
        registry.get(WORKFLOW, DIRECT)


# ---------------------------------------------------------------- preview and admission


def test_preview_shows_the_changes_and_warnings_and_queues_nothing(tmp_path):
    controller, service = _desktop(tmp_path)
    plan = _preview(controller, tmp_path)
    assert service.calls == [] and plan.requires_opt_in
    changes = "\n".join(plan.differences)
    assert "SaveImage" in changes and "CreateVideo" in changes and "SaveVideo" in changes
    assert "PNG frames" in changes and "ComfyUI" in changes  # output meaning is explicit
    assert any("experimental" in text.lower() for text in plan.warnings)
    assert any("not been run" in text for text in plan.warnings)
    assert json.loads(plan.snapshot_json)["graph_differences"] == list(plan.differences)

    base, direct = (arm.njr for arm in plan.arms)
    base_stage, direct_stage = base.config["video_workflow"], direct.config["video_workflow"]
    for name in ("seed", "frame_count", "fps", "prompt", "negative_prompt", "source_preparation"):
        assert base_stage[name] == direct_stage[name]
    assert base.input_image_paths == direct.input_image_paths
    assert (base_stage["workflow_version"], direct_stage["workflow_version"]) == (BASE, DIRECT)
    # Each arm pins its own graph; only the experimental one records consent.
    assert "admission_contract" in base_stage["video_execution"]
    assert base_stage["video_execution"]["experimental_opt_in"] is False
    assert direct_stage["video_execution"]["experimental_opt_in"] is True
    pin = direct_stage[graphs.PIN_KEY]
    assert pin["workflow_version"] == DIRECT and len(pin["implementation_sha256"]) == 64
    assert list(pin["changes"]) == list(plan.differences)
    assert plan.arms[0].value != plan.arms[1].value

    result = controller.submit_experiment(plan)
    assert len(service.calls) == 1 and len(result.job_ids) == 2


def test_absent_consent_is_refused(tmp_path):
    controller, service = _desktop(tmp_path)
    for consent in (False, None, "yes"):
        with pytest.raises(ExperimentRefused, match="opt-in"):
            _preview(controller, tmp_path, experimental_opt_in=consent)
    # The changes stay readable without consent.
    assert graphs.describe_graph_experiment(REVIEW).differences

    # A plan whose consent was removed after Preview is refused at Queue too.
    plan = _preview(controller, tmp_path)

    def withdraw(node):
        if "experimental_opt_in" in node:
            node["experimental_opt_in"] = False

    arm = replace(plan.arms[1], njr=_edited(plan.arms[1].njr, withdraw))
    with pytest.raises(ExperimentRefused, match="opt-in"):
        controller.submit_experiment(replace(plan, arms=(plan.arms[0], arm)))
    assert service.calls == []


def test_an_arm_that_changes_anything_else_is_refused(tmp_path):
    controller, service = _desktop(tmp_path)
    plan = _preview(controller, tmp_path)

    def reseed(node):
        if node.get("seed") == 1219:
            node["seed"] = 1220

    arm = replace(plan.arms[1], njr=_edited(plan.arms[1].njr, reseed))
    with pytest.raises(ExperimentRefused, match="differs from arm A"):
        controller.submit_experiment(replace(plan, arms=(plan.arms[0], arm)))
    assert service.calls == []


@pytest.mark.parametrize(
    ("candidates", "form", "reason"),
    [
        (["1.8.0"], {}, "not a registered graph experiment"),
        (["9.9.9"], {}, "not a registered graph experiment"),
        ([DIRECT, DIRECT], {}, "distinct"),
        ([], {}, "1 to 3"),
        ([DIRECT], {"workflow_version": "1.6.0"}, "compares with version 1.7.0"),
    ],
)
def test_only_registered_revisions_of_the_chosen_baseline_compare(
    tmp_path, candidates, form, reason
):
    controller, service = _desktop(tmp_path)
    with pytest.raises(ExperimentRefused, match=reason):
        controller.preview_experiment(
            source_image_path=_source(tmp_path),
            form_data=_form(**form),
            variable_name=graphs.GRAPH_VARIABLE,
            candidates=candidates,
        )
    assert service.calls == []


def test_changed_input_after_preview_refuses_the_whole_experiment(tmp_path):
    controller, service = _desktop(tmp_path)
    plan = _preview(controller, tmp_path)
    Image.new("RGB", (768, 768), "red").save(tmp_path / "source.png")
    with pytest.raises(ExperimentRefused):
        controller.submit_experiment(plan)
    assert service.calls == []


def test_the_pc_form_offers_the_graph_and_shows_changes_before_queue(tmp_path):
    controller, service = _desktop(tmp_path)
    record = controller.workflow_record(WORKFLOW, BASE)
    assert record["operator_controls"] is None
    [control] = record["vary_controls"]
    assert control["name"] == graphs.GRAPH_VARIABLE and control["choices"] == [DIRECT]
    assert controller.workflow_record(WORKFLOW, "1.6.0")["vary_controls"] is None

    session = VideoExperimentSession(
        resolve_baseline=controller.resolve_experiment_baseline,
        build_preview=controller.preview_experiment,
        submit_plan=controller.submit_experiment,
    )
    session.apply_controls(record["vary_controls"])
    session.set_enabled(True)
    session.set_candidate(0, DIRECT)
    form = _form(experimental_opt_in=False)
    source = str(_source(tmp_path))
    assert BASE in session.baseline_text(form)
    assert session.queue(source, form) == []  # Queue without a shown preview does nothing
    assert session.build_preview(source, form), session.message
    assert session.preview.differences and session.preview.warnings
    assert service.calls == []
    assert len(session.queue(source, form)) == 2
    assert form["experimental_opt_in"] is False  # consent belongs to the shown experiment only


# ---------------------------------------------------------------- fake runs, manifests, replay


class _BothComfy(_FramesComfy):
    """Fake history: PNG frames for SaveImage, or node 58's ``images`` holding one MP4."""

    direct_names = ("wan22_job_00001_.mp4",)

    def __init__(self, tmp):
        super().__init__(tmp, frames=17)
        for name in ("CreateVideo", "SaveVideo"):
            self.info[name] = {"input": {"required": {}}}

    def get_history(self, prompt_id=None, **kw):
        history = super().get_history(prompt_id, **kw)
        nodes = (self.queued[-1].get("prompt") or {}).values()
        if any(node["class_type"] == "SaveVideo" for node in nodes):
            images = [
                {"filename": name, "subfolder": "video", "type": "output"}
                for name in self.direct_names
            ]
            history[prompt_id]["outputs"] = {"58": {"images": images, "animated": [True]}}
        return history

    def download_view(self, filename, destination, **_kw):
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".png":
            Image.new("RGB", (480, 832), "navy").save(path)
        else:
            path.write_bytes(b"direct clip")
        return path


@pytest.fixture
def stack(tmp_path, monkeypatch):
    def encode(**kwargs):
        Path(kwargs["output_path"]).write_bytes(b"local clip")
        return Path(kwargs["output_path"])

    monkeypatch.setattr("src.video.frames_out.export_image_sequence_video", encode)
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.write_video_container_metadata", lambda *_a, **_k: True
    )
    client = _BothComfy(tmp_path)
    backend = _backend(client)
    registry = WorkflowRegistry()
    for version in (BASE, DIRECT):
        registry.register(_registry().get(WORKFLOW, version, allow_experimental=True))
    backend._workflow_registry = registry
    repo, queue, service, pipeline = _build_stack(tmp_path, [backend])
    controller, _ = _desktop(tmp_path, service)
    yield SimpleNamespace(
        client=client,
        registry=registry,
        repo=repo,
        queue=queue,
        service=service,
        pipeline=pipeline,
        controller=controller,
        output=tmp_path / "output",
    )
    service.runner.stop()
    repo.close()


def test_both_arms_run_with_their_own_manifests_and_replay_exactly(tmp_path, stack):
    result = stack.controller.submit_experiment(_preview(stack.controller, tmp_path))
    for job_id in result.job_ids:
        stack.service.runner.run_once(stack.queue.get_job(job_id))
        done = stack.repo.get_job(job_id)
        assert done.status is JobStatus.COMPLETED, done.error_message or done.result
    manifests = [
        data
        for path in stack.output.rglob("*.json")
        if "compiled_workflow" in (data := json.loads(path.read_text(encoding="utf-8")))
    ]
    by_version = {m["compiled_workflow"]["workflow_version"]: m for m in manifests}
    assert len(manifests) == 2 and set(by_version) == {BASE, DIRECT}
    assert "frames_out" in by_version[BASE] and "frames_out" not in by_version[DIRECT]
    evidence = by_version[DIRECT]["compiled_workflow"]["compiler_metadata"][graphs.PIN_KEY]
    assert evidence["workflow_version"] == DIRECT and evidence["changes"]

    first = [payload["prompt"] for payload in stack.client.queued]
    assert first[0] != first[1]
    for index, job_id in enumerate(result.job_ids):
        assert stack.pipeline.replay_job_from_history(job_id) == 1
        [replay] = stack.queue.list_jobs(JobStatus.QUEUED)
        original = normalized_job_from_snapshot(stack.queue.get_job(job_id).snapshot)
        again = replay._normalized_record
        assert again.config["video_workflow"] == original.config["video_workflow"]
        stack.service.runner.run_once(replay)
        assert stack.repo.get_job(replay.job_id).status is JobStatus.COMPLETED
        sent = json.dumps(stack.client.queued[-1]["prompt"], sort_keys=True)
        assert sent.replace(replay.job_id, job_id) == json.dumps(first[index], sort_keys=True)

    # A finished run approves and selects nothing.
    assert _registry().get(WORKFLOW, DIRECT, allow_experimental=True).is_experimental
    assert stack.controller.build_default_form_state()["workflow_version"] != DIRECT


@pytest.mark.parametrize("names", [("a_b_00001_.png",), ("a.mp4", "b.mp4"), ("a.gif",)])
def test_the_direct_arm_accepts_only_one_mp4(tmp_path, stack, names):
    result = stack.controller.submit_experiment(_preview(stack.controller, tmp_path))
    stack.client.direct_names = names
    stack.service.runner.run_once(stack.queue.get_job(result.job_ids[1]))
    done = stack.repo.get_job(result.job_ids[1])
    assert done.status is JobStatus.FAILED
    assert "one MP4" in str(done.error_message or done.result)


@pytest.mark.parametrize("defect", ["graph", "source"])
def test_a_changed_revision_or_picture_is_refused_before_dispatch(tmp_path, stack, defect):
    plan = _preview(stack.controller, tmp_path)
    result = stack.controller.submit_experiment(plan)
    if defect == "graph":
        spec = stack.registry.get(WORKFLOW, DIRECT, allow_experimental=True)
        spec.backend_defaults["prompt_template"]["9"]["inputs"]["steps"] = 21
    else:
        Image.new("RGB", (480, 832), "red").save(plan.arms[1].njr.input_image_paths[0])
    stack.service.runner.run_once(stack.queue.get_job(result.job_ids[1]))
    assert stack.repo.get_job(result.job_ids[1]).status is JobStatus.FAILED
    assert stack.client.queued == []


def test_a_job_without_its_graph_pin_is_refused_at_queue(tmp_path, stack):
    njr = _preview(stack.controller, tmp_path).arms[1].njr
    bare = _edited(njr, lambda node: node.pop(graphs.PIN_KEY, None))
    with pytest.raises(ValueError, match="graph experiment"):
        stack.service.submit_njrs([bare], SubmissionPolicy())
