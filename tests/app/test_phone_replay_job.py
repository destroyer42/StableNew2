"""PHONE-RERUN on the PC: ``replay_job`` (Run this again) through the desktop's own replay path.

Hermetic: temporary images, a history source handed to the real replay and variation compilers, the queue's own
admission check (stubbed only where a test needs a model or workflow version that is no longer registered), and
``GatewayActions`` over them with a recorded admission. No backend, queue or GPU.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from src.app import site_phone_followup
from src.app.phone_control import registry, replay_job
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import settings_section
from src.app.review_gateway_actions import ActionInput, AppActionCompiler, GatewayActions
from src.app.review_gateway_protocol import EXTENSION_ACTIONS, acknowledgement, parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_preview_host import PhonePreviewHost
from src.pipeline import execution_admission
from src.pipeline.history_variation_marker import is_history_variation
from src.pipeline.job_models_v2 import SourceKind
from tests.app.test_phone_control_prompt_edit import _record
from tests.app.test_review_gateway_rework_settings import _raw, _schema_check
from tests.helpers.njr_factory import make_stage_config


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "#223344").save(path)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _source(monkeypatch, record=None, snapshot="fp-1") -> None:
    record = record or _record()
    monkeypatch.setattr(
        site_phone_followup, "verified_history_source", lambda *_args: (record, snapshot)
    )


@pytest.fixture(autouse=True)
def _admission(monkeypatch):
    """The queue's own check is the real one in the happy path's shape; these tests are about the handler."""

    monkeypatch.setattr(execution_admission, "require_execution_admission", lambda _job: None)


def _compiler(tmp_path) -> AppActionCompiler:
    app = SimpleNamespace(_is_shutting_down=False, _ui_dispatch=lambda callback: callback())
    host = PhonePreviewHost(app, Mock(), tmp_path / "records.jsonl")
    return AppActionCompiler(host, repository=Mock(), output_root=tmp_path)


def _compile(tmp_path, image, **settings):
    return _compiler(tmp_path).compile(
        "replay_job", image, _digest(image), (99,), ActionInput(settings=tuple(settings.items()))
    )


def _refused(tmp_path, image, **settings) -> ActionRefused:
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, image, **settings)
    return refused.value


def _form(compiled) -> dict[str, dict]:
    return {item["key"]: item for item in compiled.adjustable["settings"]}


# -- replay ---------------------------------------------------------------------------------------------------------


def test_with_no_settings_it_is_the_stored_recipe_as_a_new_linked_job(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image)

    [job] = compiled.records
    assert job.job_id != "parent-job"
    assert job.source.kind is SourceKind.HISTORY_REPLAY and job.source.parent_job_id == "parent-job"
    assert job.source.parent_artifact_id == f"sha256:{_digest(image)}"
    assert not is_history_variation(job.source.metadata)
    assert (job.seed, job.steps, job.cfg_scale, job.base_model) == (1234, 30, 6.5, "sdxl")
    assert (job.positive_prompt, job.negative_prompt) == (
        "a red fox, <lora:fox:0.8>, golden hour",
        "blurry, lowres",
    )
    assert (compiled.kind, compiled.reprocess, compiled.changes, compiled.title) == (
        "followup",
        False,
        (),
        "Run this again",
    )
    assert any("exactly as it was recorded" in line for line in compiled.lines)


def test_the_form_lists_what_a_variation_may_change_with_the_recorded_values(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)

    form = _form(_compile(tmp_path, image))

    assert list(form) == ["steps", "cfg", "seed"]
    assert (form["steps"]["default"], form["cfg"]["default"]) == (30, 6.5)
    assert (form["seed"]["default"], form["seed"]["default_label"]) == ("keep", "1234")


def test_settings_that_equal_the_recorded_ones_are_still_a_replay(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image, steps=30, cfg=6.5, seed="keep")

    assert compiled.changes == () and compiled.settings == {}
    assert not is_history_variation(compiled.records[0].source.metadata)


# -- variation ------------------------------------------------------------------------------------------------------


def test_changed_settings_make_a_variation_marked_as_one_and_say_original_to_new(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image, steps=45, cfg=8.0)

    [job] = compiled.records
    assert job.source.kind is SourceKind.HISTORY_REPLAY and job.source.parent_job_id == "parent-job"
    assert is_history_variation(job.source.metadata)
    assert (job.steps, job.cfg_scale, job.seed) == (45, 8.0, 1234)
    assert compiled.title == "Run a variation"
    assert [(c["key"], c["from"], c["to"]) for c in compiled.changes] == [
        ("steps", "30", "45"),
        ("cfg", "6.5", "8"),
    ]
    assert any("Steps 30 → 45" in line for line in job.extra_metadata["phone_settings_changes"])
    assert job.extra_metadata["phone_settings"] == {"steps": 45, "cfg": 8.0}
    assert compiled.settings == {"steps": 45, "cfg": 8.0}


def test_a_new_seed_is_a_variation_and_random_is_minus_one(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    assert _compile(tmp_path, image, seed=77).records[0].seed == 77
    random = _compile(tmp_path, image, seed="random")
    assert random.records[0].seed == -1
    assert [(c["key"], c["from"], c["to"]) for c in random.changes] == [("seed", "1234", "random")]


def test_a_value_beyond_its_bound_is_clamped_and_says_so(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image, steps=900)

    assert compiled.records[0].steps == 150
    assert compiled.changes[0]["note"] == "clamped"


def test_the_two_ways_have_different_revisions(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    assert (
        _compile(tmp_path, image).identity
        != _compile(tmp_path, image, steps=45).identity
        != _compile(tmp_path, image, steps=46).identity
    )


def test_a_multi_stage_recipe_can_be_replayed_but_not_varied(tmp_path, image, monkeypatch):
    stages = (
        make_stage_config(steps=30, cfg_scale=6.5, model="sdxl"),
        make_stage_config(stage_type="adetailer", model="sdxl"),
    )
    _source(monkeypatch, _record(stage_chain=stages))

    plain = _compile(tmp_path, image)

    assert plain.adjustable is None and plain.records[0].stage_chain_labels == [
        s.stage_type for s in stages
    ]
    assert any("Only a plain text-to-image recipe" in line for line in plain.lines)
    assert _refused(tmp_path, image, steps=40).detail == "recipe_not_variable"


# -- refusals -------------------------------------------------------------------------------------------------------


def test_a_model_or_workflow_version_that_is_no_longer_registered_is_refused_with_its_reason(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)

    def refuse(_job):
        raise ValueError(
            r"image backend 'old_backend' is not registered (C:\models\old.safetensors/x)"
        )

    monkeypatch.setattr(execution_admission, "require_execution_admission", refuse)

    for settings in ({}, {"steps": 45}):
        refused = _refused(tmp_path, image, **settings)
        assert refused.detail == "not_registered"
        why = refused.result["why"]
        assert "no longer registered" in why and "old_backend" in why
        assert "\\" not in why and "/" not in why and len(why) <= 300
        _schema_check("control_result_replay_job", refused.result)


def test_there_is_no_fallback_to_the_current_version(tmp_path, image, monkeypatch):
    _source(monkeypatch)
    seen = []

    def refuse(job):
        seen.append(job)
        raise ValueError("not registered")

    monkeypatch.setattr(execution_admission, "require_execution_admission", refuse)

    assert _refused(tmp_path, image).detail == "not_registered"
    assert (
        len(seen) == 1 and seen[0].base_model == "sdxl"
    )  # the recorded recipe, nothing substituted


def test_a_picture_with_no_job_behind_it_is_refused(tmp_path, image, monkeypatch):
    def missing(*_args):
        raise SiteOutputError("followup_provenance_unverified")

    monkeypatch.setattr(site_phone_followup, "verified_history_source", missing)
    monkeypatch.setattr(site_phone_followup, "verified_recipe_source", missing)

    refused = _refused(tmp_path, image)

    assert refused.detail == "provenance_unverified"


def test_a_changed_file_a_video_variants_or_no_application_are_refused(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)
    compiler = _compiler(tmp_path)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00")
    cases = (
        (compiler, image, "0" * 64, ActionInput(), "source_changed"),
        (compiler, video, _digest(video), ActionInput(), "not_an_image"),
        (
            compiler,
            image,
            _digest(image),
            ActionInput(variants=("steps", (20, 30))),
            "control_unavailable",
        ),
        (
            AppActionCompiler(host=None, repository=None, output_root=tmp_path),
            image,
            _digest(image),
            ActionInput(),
            "control_unavailable",
        ),
    )
    for found, path, digest, asked, detail in cases:
        with pytest.raises(ActionRefused) as refused:
            found.compile("replay_job", path, digest, (1,), asked)
        assert refused.value.detail == detail


@pytest.mark.parametrize(
    "settings, detail",
    [
        ({"steps": "many"}, "setting_invalid"),
        ({"denoise": 0.4}, "setting_unknown"),
        ({"seed": 1.5}, "setting_invalid"),
    ],
)
def test_what_a_variation_may_not_change_is_refused(tmp_path, image, monkeypatch, settings, detail):
    _source(monkeypatch)

    assert _refused(tmp_path, image, **settings).detail == detail


def test_a_source_that_changed_before_admission_is_refused(tmp_path, image, monkeypatch):
    _source(monkeypatch)
    compiled = _compile(tmp_path, image)
    compiled.require_current()

    _source(monkeypatch, snapshot="fp-other")

    with pytest.raises(ActionRefused) as refused:
        compiled.require_current()
    assert refused.value.detail == "source_changed"


def test_the_other_actions_still_refuse_variant_style_settings(tmp_path, image):
    with pytest.raises(ActionRefused) as refused:
        replay_job.HANDLER.compile_action(
            ControlContext(), "more_like_this", image, _digest(image), (1,), ActionInput()
        )
    assert refused.value.detail == "setting_unknown"


# -- wiring ---------------------------------------------------------------------------------------------------------


def test_the_action_is_registered_and_only_for_a_gateway_that_lists_the_feature(tmp_path):
    assert registry.ACTIONS["replay_job"] is replay_job.HANDLER
    assert "replay_job" in EXTENSION_ACTIONS
    [source] = replay_job.HANDLER.section_sources(ControlContext())
    assert source.feature == "replay_job" == replay_job.FEATURE
    [section] = source.build()
    assert section.name == "replay"
    _schema_check("section_body_replay", section.body)


def test_the_settings_section_carries_the_form_for_an_away_pc(tmp_path):
    host = PhonePreviewHost(SimpleNamespace(), Mock(), tmp_path / "records.jsonl")

    section = settings_section(
        ControlContext(host=host), lambda: ("Euler",), handlers=(replay_job.HANDLER,)
    )

    _schema_check("section_body_settings", section.body)
    [found] = [s for s in section.body["sets"] if s["target"] == "replay_job"]
    assert found["action"] == "replay_job"
    assert [s["key"] for s in found["settings"]] == ["steps", "cfg", "seed"]


# -- through the gateway's steps ------------------------------------------------------------------------------------


class _Phone:
    def __init__(self, tmp_path, image) -> None:
        self.image = image
        self.ledger = SyncLedger(tmp_path / "ledger.sqlite3")
        self.admitted: list = []
        self.actions = GatewayActions(
            self.ledger,
            _compiler(tmp_path),
            lambda _owner, _receipt, compiled, _warnings, runs_next: self.admitted.append(
                (compiled, runs_next)
            )
            or [record.job_id for record in compiled.records],
            owner_of=lambda device: device,
        )

    def send(self, params):
        raw = _raw(params, "replay_job")
        raw["target"] = {"library_id": "a" * 32, "sha256": _digest(self.image)}
        record = parse_record(raw)
        outcome = self.actions.handle(record, self.image)
        if outcome.receipt:
            _schema_check(
                "acknowledgement",
                acknowledgement(
                    record.record_id,
                    outcome.outcome,
                    reason_code=outcome.reason,
                    receipt=outcome.receipt,
                ),
            )
        return record, outcome


@pytest.fixture
def phone(tmp_path, image, monkeypatch):
    _source(monkeypatch)
    found = _Phone(tmp_path, image)
    yield found
    found.ledger.close()


def test_prepare_shows_original_to_new_and_confirm_admits_what_was_shown(phone):
    _, plain = phone.send({"step": "prepare"})
    assert plain.receipt["settings"]["action"] == "replay_job"
    assert plain.receipt["action_summary"]["title"] == "Run this again"
    prepared, varied = phone.send({"step": "prepare", "settings": {"steps": 45, "seed": 9}})
    summary = varied.receipt["action_summary"]
    assert summary["revision"] != plain.receipt["action_summary"]["revision"]
    assert summary["title"] == "Run a variation" and summary["job_count"] == 1
    assert [(c["key"], c["from"], c["to"]) for c in summary["changes"]] == [
        ("steps", "30", "45"),
        ("seed", "1234", "9"),
    ]
    assert phone.admitted == []

    _, done = phone.send(
        {
            "step": "confirm",
            "prepared_record": prepared.record_id,
            "summary_revision": summary["revision"],
        }
    )

    assert done.outcome == "applied", done
    [(compiled, runs_next)] = phone.admitted
    assert not runs_next
    assert (compiled.records[0].steps, compiled.records[0].seed) == (45, 9)
    assert compiled.provenance["name"] == "replay_job"
    assert compiled.provenance["settings"] == {"steps": 45, "seed": 9}


def test_an_exact_replay_is_confirmed_as_a_replay(phone):
    prepared, plain = phone.send({"step": "prepare"})
    summary = plain.receipt["action_summary"]

    _, done = phone.send(
        {
            "step": "confirm",
            "prepared_record": prepared.record_id,
            "summary_revision": summary["revision"],
        }
    )

    assert done.outcome == "applied", done
    [(compiled, _next)] = phone.admitted
    assert not is_history_variation(compiled.records[0].source.metadata)
    assert compiled.records[0].source.parent_job_id == "parent-job"


def test_a_request_made_while_the_pc_was_away_is_queued_on_arrival(phone):
    _, done = phone.send({"step": "queue", "settings": {"cfg": 9}})

    assert done.outcome == "applied", done
    [(compiled, _next)] = phone.admitted
    assert compiled.deferred and compiled.provenance["deferred"] is True
    assert compiled.records[0].cfg_scale == 9
    assert done.receipt["action_summary"]["changes"]


def test_a_refusal_answers_with_its_code_and_reason_at_prepare_and_at_queue(phone, monkeypatch):
    def refuse(_job):
        raise ValueError("the workflow version is not registered")

    monkeypatch.setattr(execution_admission, "require_execution_admission", refuse)

    for step in ("prepare", "queue"):
        _, outcome = phone.send({"step": step})
        assert (outcome.outcome, outcome.reason) == ("refused", "action_unavailable")
        assert outcome.receipt["detail"] == "not_registered"
        assert "no longer registered" in outcome.receipt["result"]["replay_job"]["why"]
    assert phone.admitted == []


# -- a missing upscaler ----------------------------------------------------------------------------------------------


def _with_upscalers(tmp_path, *names) -> AppActionCompiler:
    entries = [SimpleNamespace(name=name, raw={"name": name}) for name in names]
    app = SimpleNamespace(
        _is_shutting_down=False,
        _ui_dispatch=lambda callback: callback(),
        app_state=SimpleNamespace(resources={"upscalers": entries}),
    )
    host = PhonePreviewHost(app, Mock(), tmp_path / "records.jsonl")
    context = ControlContext(app=app, host=host, repository=Mock(), output_root=tmp_path)
    return AppActionCompiler(host, Mock(), tmp_path, context=context)


def _upscaled_record(*extra_stages):
    first = make_stage_config(
        steps=30, cfg_scale=6.5, model="sdxl", extra={"hr_upscaler": "Missing"}
    )
    return _record(stage_chain=(first, *extra_stages))


@pytest.fixture
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.controller.pipeline_controller_services.upscaler_admission.classify_record",
        lambda _record: SimpleNamespace(held_by_webui_outage=True),
    )


@pytest.mark.parametrize("settings", [(), (("steps", 45),)])
def test_a_missing_upscaler_is_refused_with_the_desktop_words(
    tmp_path, image, monkeypatch, _forge, settings
):
    _source(monkeypatch, _upscaled_record())

    with pytest.raises(ActionRefused) as refused:
        _with_upscalers(tmp_path, "Lanczos").compile(
            "replay_job", image, _digest(image), (99,), ActionInput(settings=settings)
        )

    assert refused.value.detail == "model_unavailable"
    assert "'Missing' is not installed" in refused.value.result["why"]


@pytest.mark.parametrize("names", [("Lanczos", "Missing"), ()])
def test_an_installed_or_unknown_upscaler_does_not_block(
    tmp_path, image, monkeypatch, _forge, names
):
    _source(monkeypatch, _upscaled_record())

    compiled = _with_upscalers(tmp_path, *names).compile(
        "replay_job", image, _digest(image), (99,), ActionInput()
    )

    assert len(compiled.records) == 1


def test_more_like_this_of_a_whole_recipe_is_refused_too(tmp_path, image, monkeypatch, _forge):
    record = _upscaled_record(make_stage_config(stage_type="adetailer", model="sdxl"))

    def not_variable(*_args):
        raise SiteOutputError("followup_provenance_unverified")

    monkeypatch.setattr(site_phone_followup, "verified_history_source", not_variable)
    monkeypatch.setattr(
        site_phone_followup, "verified_recipe_source", lambda *_args: (record, "fp-1")
    )

    with pytest.raises(ActionRefused) as refused:
        _with_upscalers(tmp_path, "Lanczos").compile(
            "more_like_this", image, _digest(image), (99,), ActionInput()
        )

    assert refused.value.detail == "choice_unavailable"
