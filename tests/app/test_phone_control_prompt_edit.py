"""PHONE-CONTROL P2 (CTL-PROMPT) on the PC: ``prompt_edit`` compiled through the existing compilers.

Hermetic: temporary images, a history source handed to the real variation compiler, the desktop's real Review img2img
compile for a rework, and ``GatewayActions`` over them with a recorded admission. No backend, queue or GPU.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from src.app import site_phone_followup
from src.app.phone_control import prompt_edit
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import settings_section
from src.app.review_gateway_actions import ActionInput, AppActionCompiler, GatewayActions
from src.app.review_gateway_protocol import acknowledgement, parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_preview_host import PhonePreviewHost
from src.controller.app_controller import AppController
from src.controller.review_batch_service import prepare_review_batch
from src.image_backends import comfy_qwen_edit
from src.image_backends.forge_klein_profile import latest_klein_profile
from src.pipeline import klein_edit_reprocess
from src.pipeline.job_models_v2 import LoRATag, SourceKind, StagePromptInfo
from src.pipeline.phone_settings_provenance import phone_settings_block, phone_settings_text
from src.review.workflow_adapter import ReviewWorkflowAdapter
from tests.app.test_review_gateway_rework_settings import (
    MODELS,
    PACK,
    _raw,
    _schema_check,
    _sent_to_the_backend,
)
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config

POSITIVE = "a red fox, <lora:fox:0.8>, golden hour"
NEGATIVE = "blurry, lowres"
#: What the picture's own metadata records, which a rework starts from.
BASELINE = {
    "model": "sdxl",
    "prompt": POSITIVE,
    "negative_prompt": NEGATIVE,
    "config": {"seed": 4321},
}


@pytest.fixture(autouse=True)
def _hermetic_edits(tmp_path, monkeypatch):
    from src.pipeline import image_edit_inputs

    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: tmp_path / "state" / "edit_inputs"
    )


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "#223344").save(path)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _record(**kwargs):
    config = {
        "model": "sdxl",
        "prompt": POSITIVE,
        "negative_prompt": NEGATIVE,
        "sampler_name": "DPM++ 2M",
        "scheduler": "karras",
        "steps": 30,
        "cfg_scale": 6.5,
        "seed": 1234,
        "width": 832,
        "height": 1216,
    }
    options = {
        "positive_prompt": POSITIVE,
        "negative_prompt": NEGATIVE,
        "seed": 1234,
        "steps": 30,
        "cfg_scale": 6.5,
        "config": config,
        "backend_options": {"image": {"backend_id": "forge_webui"}},
        "prompt_pack_id": "foxes",
        "prompt_pack_name": "foxes",
        "job_id": "parent-job",
        "stage_chain": (make_stage_config(steps=30, cfg_scale=6.5, model="sdxl"),),
        "lora_tags": (LoRATag(name="fox", weight=0.8),),
        "txt2img_prompt_info": StagePromptInfo(POSITIVE, POSITIVE, NEGATIVE, NEGATIVE, False, None),
        "extra_metadata": {
            "phone_settings": {"denoise": 0.9},
            "phone_settings_changes": ["Denoise 0.3 → 0.9"],
            "phone_control": {"name": "another_model"},
        },
    }
    options.update(kwargs)
    return make_pipeline_njr(**options)


def _source(monkeypatch, record=None) -> None:
    """The picture's History job is ``record``."""

    record = record or _record()
    monkeypatch.setattr(
        site_phone_followup, "verified_history_source", lambda *_args: (record, "fp-1")
    )


def _no_source(monkeypatch) -> None:
    def missing(*_args):
        raise SiteOutputError("followup_provenance_unverified")

    monkeypatch.setattr(site_phone_followup, "verified_history_source", missing)
    monkeypatch.setattr(site_phone_followup, "verified_recipe_source", missing)


def _app(baseline=BASELINE, samplers=("Euler", "DPM++ 2M")):
    controller = SimpleNamespace(
        override_pack_config_enabled=False,
        _get_selected_pack=lambda: SimpleNamespace(name="p", config=json.loads(json.dumps(PACK))),
        _append_log=lambda _text: None,
    )
    return SimpleNamespace(
        _is_shutting_down=False,
        _ui_dispatch=lambda callback: callback(),
        build_reprocess_config=lambda stages: AppController.build_reprocess_config(
            controller, stages
        ),
        extract_reprocess_baseline=lambda path: json.loads(json.dumps(baseline)),
        app_state=SimpleNamespace(
            resources={"models": MODELS, "samplers": list(samplers)}, adetailer_detectors=[]
        ),
    )


def _compiler(tmp_path, **options) -> AppActionCompiler:
    host = PhonePreviewHost(_app(**options), Mock(), tmp_path / "records.jsonl")
    return AppActionCompiler(host, repository=Mock(), output_root=tmp_path)


def _compile(tmp_path, image, compiler=None, **settings):
    compiler = compiler or _compiler(tmp_path)
    return compiler.compile(
        "prompt_edit", image, _digest(image), (99,), ActionInput(settings=tuple(settings.items()))
    )


def _refused(tmp_path, image, **settings) -> str:
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, image, **settings)
    return refused.value.detail


def _editor(found) -> dict:
    """What the phone's editor starts from, read from the descriptors of an answer."""

    sets = getattr(found, "adjustable", found)
    items = {item["key"]: item for item in sets["settings"]}
    mode = items["mode"]
    return {
        "mode": mode["default"],
        "modes": [choice["id"] for choice in mode["choices"]],
        "note": mode.get("help", ""),
        "positive": items["positive"]["value"],
        "negative": items["negative"]["value"],
        "negative_editable": items["negative"].get("editable", True),
        "positive_cut": items["positive"].get("cut", False),
    }


def _entries(compiled) -> dict[str, dict]:
    return {entry["key"]: entry for entry in compiled.changes}


# -- regenerate -----------------------------------------------------------------------------------------------------


def test_regenerate_is_the_default_and_keeps_the_seed_and_everything_else(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image)

    [job] = compiled.records
    assert job.source.kind is SourceKind.HISTORY_REPLAY and job.source.parent_job_id == "parent-job"
    assert job.source.parent_artifact_id == f"sha256:{_digest(image)}"
    assert (job.seed, job.positive_prompt, job.negative_prompt) == (1234, POSITIVE, NEGATIVE)
    assert (job.steps, job.cfg_scale, job.base_model) == (30, 6.5, "sdxl")
    assert (compiled.kind, compiled.reprocess, compiled.changes) == ("followup", False, ())
    assert _editor(compiled) == {
        "positive": POSITIVE,
        "negative": NEGATIVE,
        "mode": "regenerate",
        "modes": ["regenerate", "rework", "klein_edit", "edit", "qwen_edit"],
        "note": "",
        "negative_editable": True,
        "positive_cut": False,
    }
    assert any("same picture" in line for line in compiled.lines)


def test_an_edited_prompt_is_replaced_and_the_seed_stays(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(
        tmp_path, image, positive="a red fox, <lora:fox:0.8>, in the snow", negative="blurry"
    )

    [job] = compiled.records
    assert job.positive_prompt == "a red fox, <lora:fox:0.8>, in the snow"
    assert job.negative_prompt == "blurry"
    assert job.seed == 1234 and job.config["prompt"] == job.positive_prompt
    assert _entries(compiled) == {
        "positive": {"key": "positive", "label": "Prompt", "from": "", "to": "in the snow"},
        "positive_removed": {
            "key": "positive_removed",
            "label": "Prompt",
            "from": "golden hour",
            "to": "removed",
        },
        "negative_removed": {
            "key": "negative_removed",
            "label": "Negative prompt",
            "from": "lowres",
            "to": "removed",
        },
    }
    metadata = job.extra_metadata
    assert metadata["phone_settings"] == {
        "mode": "regenerate",
        "positive": job.positive_prompt,
        "negative": "blurry",
    }
    assert phone_settings_text(metadata) == (
        "Prompt + in the snow · Prompt − golden hour · Negative prompt − lowres"
    )
    # This request's own record replaces what an earlier phone rework left on the source.
    assert compiled.settings == metadata["phone_settings"]


def test_a_prompt_that_only_differs_in_spacing_is_not_an_edit(tmp_path, image, monkeypatch):
    _source(monkeypatch, _record(positive_prompt="a fox,\n  in the snow"))

    compiled = _compile(tmp_path, image, positive="a fox, in the snow")

    assert compiled.changes == ()
    assert compiled.records[0].positive_prompt == "a fox,\n  in the snow"


def test_removing_a_lora_tag_drops_its_record(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    [job] = _compile(tmp_path, image, positive="a red fox").records

    assert job.provenance.lora_tags == ()


def test_the_settings_under_the_prompt_go_into_the_regeneration(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image, steps=900, cfg=5, seed="random")

    [job] = compiled.records
    assert (job.steps, job.cfg_scale, job.seed) == (150, 5.0, -1)
    assert _entries(compiled)["steps"] == {
        "key": "steps",
        "label": "Steps",
        "from": "30",
        "to": "150",
        "note": "clamped",
    }
    assert _entries(compiled)["seed"] == {
        "key": "seed",
        "label": "Seed",
        "from": "1234",
        "to": "random",
    }
    [numbered] = _compile(tmp_path, image, seed=7).records
    assert numbered.seed == 7


def test_values_asking_for_todays_values_change_nothing(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image, steps=30, cfg=6.5, seed="keep", mode="regenerate")

    assert compiled.changes == () and compiled.settings == {"mode": "regenerate"}


def test_a_random_source_seed_is_replaced_by_the_one_the_picture_recorded(
    tmp_path, image, monkeypatch
):
    record = _record(seed=-1)
    _no_source(monkeypatch)
    monkeypatch.setattr(
        site_phone_followup, "verified_recipe_source", lambda *_args: (record, "fp-2")
    )
    monkeypatch.setattr(
        PhonePreviewHost,
        "gateway_recorded",
        lambda self, path: {"stage_manifest": {"stage": "txt2img", "seeds": {"final_seed": 8675}}},
    )

    compiled = _compile(tmp_path, image)

    assert compiled.records[0].seed == 8675 and _editor(compiled)["mode"] == "regenerate"
    assert compiled.resolved["seed"] == {"value": 8675, "source": "recorded"}


def test_a_source_without_a_seed_can_only_be_reworked(tmp_path, image, monkeypatch):
    record = _record(seed=-1)
    _no_source(monkeypatch)
    monkeypatch.setattr(
        site_phone_followup, "verified_recipe_source", lambda *_args: (record, "fp")
    )

    compiled = _compile(tmp_path, image)

    assert _editor(compiled)["modes"] == ["rework", "klein_edit", "edit", "qwen_edit"]
    assert "seed" in _editor(compiled)["note"]


def test_a_negative_prompt_the_model_does_not_take_is_set_by_the_model(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)
    from src.pipeline import history_variation_compiler as variations

    monkeypatch.setattr(variations, "negative_prompt_editable", lambda _source: False)

    compiled = _compile(tmp_path, image, negative="extra fingers")

    assert compiled.records[0].negative_prompt == NEGATIVE
    assert _editor(compiled)["negative_editable"] is False
    assert _entries(compiled)["negative"]["note"] == "policy_owned"


# -- rework ---------------------------------------------------------------------------------------------------------


def test_a_rework_replaces_the_prompt_through_img2img_of_this_picture(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(
        tmp_path, image, mode="rework", positive="a blue heron", negative="text", denoise=0.55
    )

    [job] = compiled.records
    assert job.stage_chain_labels == ["img2img"]
    assert job.source.parent_artifact_id == f"sha256:{_digest(image)}"
    assert (job.positive_prompt, job.negative_prompt) == ("a blue heron", "text")
    sent = _sent_to_the_backend(job)
    assert sent["denoising_strength"] == 0.55
    assert (compiled.kind, compiled.reprocess) == ("rework", True)
    assert _entries(compiled)["denoise"]["to"] == "0.55"
    assert phone_settings_block(job.extra_metadata)["phone_settings"] == {
        "mode": "rework",
        "positive": "a blue heron",
        "negative": "text",
        "denoise": 0.55,
    }
    assert any("img2img" in line for line in compiled.lines)


def test_a_rework_can_empty_the_negative_prompt(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image, mode="rework", negative="")

    [job] = compiled.records
    assert (job.positive_prompt, job.negative_prompt) == (POSITIVE, "")
    assert job.config.get("negative_prompt", "") == ""


def test_an_untouched_rework_runs_the_recorded_prompt(tmp_path, image, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, image, mode="rework")

    [job] = compiled.records
    assert (job.positive_prompt, job.negative_prompt) == (POSITIVE, NEGATIVE)
    assert compiled.changes == ()
    assert _editor(compiled)["mode"] == "rework" and compiled.adjustable["target"] == "prompt_edit"
    keys = [entry["key"] for entry in compiled.adjustable["settings"]]
    assert keys == ["mode", "positive", "negative", "denoise", "cfg", "steps", "sampler", "seed"]


def test_a_picture_that_cannot_be_regenerated_is_reworked_by_default(tmp_path, image, monkeypatch):
    _no_source(monkeypatch)

    compiled = _compile(tmp_path, image, positive="a blue heron")

    assert _editor(compiled)["mode"] == "rework" and _editor(compiled)["modes"] == [
        "rework",
        "klein_edit",
        "edit",
        "qwen_edit",
    ]
    assert compiled.records[0].stage_chain_labels == ["img2img"]
    assert _editor(compiled)["note"].startswith("Regenerate is not possible")
    assert _refused(tmp_path, image, mode="regenerate") == "recipe_not_variable"


def test_a_multi_stage_recipe_is_reworked(tmp_path, image, monkeypatch):
    stages = (
        make_stage_config(steps=30, cfg_scale=6.5, model="sdxl"),
        make_stage_config(stage_type="adetailer", model="sdxl"),
    )
    _source(monkeypatch, _record(stage_chain=stages))

    assert _editor(_compile(tmp_path, image))["modes"] == [
        "rework",
        "klein_edit",
        "edit",
        "qwen_edit",
    ]


# -- refusals -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "settings, detail",
    [
        ({"positive": "   "}, "prompt_required"),
        ({"positive": "<lora:../evil:1>"}, "setting_invalid"),
        ({"negative": 5}, "setting_invalid"),
        ({"mode": "upscale"}, "setting_invalid"),
        ({"steps": "many"}, "setting_invalid"),
        ({"denoise": 0.4}, "setting_unknown"),  # a rework's setting on a regeneration
        ({"mode": "rework", "upscale": 1}, "setting_unknown"),
    ],
)
def test_what_cannot_be_used_is_refused(tmp_path, image, monkeypatch, settings, detail):
    _source(monkeypatch)

    assert _refused(tmp_path, image, **settings) == detail


def test_a_changed_file_or_a_video_or_no_application_is_refused(tmp_path, image, monkeypatch):
    _source(monkeypatch)
    compiler = _compiler(tmp_path)
    options = ActionInput()
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00")
    cases = (
        (compiler, image, "0" * 64, options, "source_changed"),
        (compiler, video, _digest(video), options, "not_an_image"),
        (
            compiler,
            image,
            _digest(image),
            ActionInput(variants=("denoise", (0.1, 0.2))),
            "control_unavailable",
        ),
        (
            AppActionCompiler(host=None, repository=None, output_root=tmp_path),
            image,
            _digest(image),
            options,
            "control_unavailable",
        ),
    )
    for found, path, digest, asked, detail in cases:
        with pytest.raises(ActionRefused) as refused:
            found.compile("prompt_edit", path, digest, (1,), asked)
        assert refused.value.detail == detail


def test_a_source_that_changed_before_admission_is_refused(tmp_path, image, monkeypatch):
    _source(monkeypatch)
    compiled = _compile(tmp_path, image)
    compiled.require_current()

    monkeypatch.setattr(
        site_phone_followup, "verified_history_source", lambda *_args: (_record(), "fp-other")
    )

    with pytest.raises(ActionRefused) as refused:
        compiled.require_current()
    assert refused.value.detail == "source_changed"


def test_settings_on_the_other_prompt_actions_are_still_refused(tmp_path, image):
    compiler = _compiler(tmp_path)

    with pytest.raises(ActionRefused) as refused:
        compiler.compile(
            "prompt_tweak", image, _digest(image), (), ActionInput(settings=(("steps", 3),))
        )

    assert refused.value.detail == "setting_unknown"


# -- what the phone is sent -----------------------------------------------------------------------------------------


def test_the_prompts_cross_without_paths_but_with_their_escapes(tmp_path, image, monkeypatch):
    prompt = r"a fox \(series\), C:\Users\someone\secret\fox.png, snow"
    _source(monkeypatch, _record(positive_prompt=prompt))

    compiled = _compile(tmp_path, image)

    assert _editor(compiled)["positive"] == r"a fox \(series\), fox.png, snow"
    edited = _compile(tmp_path, image, positive=_editor(compiled)["positive"])
    assert edited.changes == () and edited.records[0].positive_prompt == prompt
    changed = _compile(tmp_path, image, positive=r"a fox \(series\), fox.png, rain \(heavy\)")
    assert _entries(changed)["positive"]["to"] == "rain (heavy)"


def test_a_prompt_too_long_to_send_is_cut_and_says_so(tmp_path, image, monkeypatch):
    _source(monkeypatch, _record(positive_prompt="fox, " * 1000))

    compiled = _compile(tmp_path, image)

    assert len(_editor(compiled)["positive"]) == 4000 and _editor(compiled)["positive_cut"] is True
    assert compiled.records[0].positive_prompt == "fox, " * 1000


def test_the_settings_section_offers_every_form(tmp_path):
    host = PhonePreviewHost(_app(), Mock(), tmp_path / "records.jsonl")

    section = settings_section(
        ControlContext(host=host), lambda: ("Euler",), handlers=(prompt_edit.HANDLER,)
    )

    _schema_check("section_body_settings", section.body)
    sets = {found["target"]: found for found in section.body["sets"]}
    assert sets["prompt_edit"]["action"] == "prompt_edit" and "prompt_edit_rework" in sets
    assert [s["key"] for s in sets["prompt_edit_edit"]["settings"]] == [
        "mode",
        "positive",
        "negative",
    ]
    assert "make the bicycle red" in sets["prompt_edit_edit"]["hint"]
    assert "make the bicycle red" in sets["prompt_edit_qwen_edit"]["hint"]
    assert "sides in multiples of 16, from 64 to 4096" in sets["prompt_edit_klein_edit"]["hint"]
    assert [s["key"] for s in sets["prompt_edit"]["settings"]] == [
        "mode",
        "positive",
        "negative",
        "steps",
        "cfg",
        "seed",
    ]
    assert prompt_edit.HANDLER.setting_sets(ControlContext()) == []


def test_a_waiting_rework_that_names_a_sampler_waits_for_forges_list(tmp_path, image):
    request = SimpleNamespace(settings=(("sampler", "Euler"),))
    for samplers, ready in (((), False), (("Euler",), True)):
        host = PhonePreviewHost(_app(samplers=samplers), Mock(), tmp_path / "records.jsonl")
        assert prompt_edit.HANDLER.ready(ControlContext(host=host), request) is ready
    assert prompt_edit.HANDLER.ready(ControlContext(), request) is True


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
        raw = _raw(params, "prompt_edit")
        raw["target"] = {"library_id": "a" * 32, "sha256": _digest(self.image)}
        record = parse_record(raw)
        outcome = self.actions.handle(record, self.image)
        acknowledgement(
            record.record_id, outcome.outcome, reason_code=outcome.reason, receipt=outcome.receipt
        )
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


# -- edit with Ideogram 4.6 ------------------------------------------------------------------------------------------


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "photo.png"
    Image.new("RGB", (832, 1216), "#223344").save(path)
    return path


def test_an_edit_is_one_ideogram_job_on_this_exact_picture(tmp_path, photo, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, photo, mode="edit", positive="make the bicycle red")

    [job] = compiled.records
    assert job.positive_prompt == "make the bicycle red" and job.negative_prompt == ""
    assert list(job.stage_chain_labels) == ["img2img"]
    assert list(job.input_image_paths) == [str(photo)]
    assert job.backend_options["image"]["model_profile"]["version"] == 3
    assert (compiled.title, compiled.kind, compiled.reprocess) == (
        "Edit with Ideogram 4.6",
        "rework",
        True,
    )
    assert _entries(compiled)["positive"]["to"] == "make the bicycle red"
    assert phone_settings_block(job.extra_metadata)["phone_settings"]["mode"] == "edit"
    editor = _editor(compiled)
    assert editor["mode"] == "edit" and editor["positive"] == ""
    assert editor["negative_editable"] is False
    compiled.require_current()


def test_an_edit_works_without_the_job_that_made_the_picture(tmp_path, photo, monkeypatch):
    _no_source(monkeypatch)

    assert _compile(tmp_path, photo, mode="edit", positive="make it night").records


def test_an_edit_without_words_answers_with_its_form(tmp_path, photo, monkeypatch):
    _source(monkeypatch)
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, photo, mode="edit")

    assert refused.value.detail == "prompt_required"
    assert _editor(refused.value.settings)["mode"] == "edit"
    assert _editor(refused.value.settings)["positive"] == ""


def test_a_picture_the_edit_cannot_take_is_refused_in_one_plain_sentence(
    tmp_path, image, monkeypatch
):
    _source(monkeypatch)
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, image, mode="edit", positive="make it red")  # 64x64

    assert refused.value.detail == "setting_invalid"
    assert refused.value.settings["hint"].startswith("The picture to edit is 64x64;")
    assert len(refused.value.settings["hint"]) < 200 and refused.value.settings["settings"] == []


@pytest.mark.parametrize(
    "settings, detail",
    [
        ({"negative": "blurry"}, "setting_invalid"),
        ({"steps": 30}, "setting_unknown"),
        ({"denoise": 0.4}, "setting_unknown"),
        ({"positive": 5}, "setting_invalid"),
        ({"positive": "<lora:fox:1> red"}, "setting_invalid"),
    ],
)
def test_an_edit_takes_only_an_instruction(tmp_path, photo, monkeypatch, settings, detail):
    _source(monkeypatch)

    assert _refused(tmp_path, photo, mode="edit", **{"positive": "red", **settings}) == detail


# -- edit with Qwen ---------------------------------------------------------------------------------------------------


@pytest.fixture
def qwen_files(monkeypatch):
    """What ComfyUI is said to lack: nothing, until a test says otherwise."""

    said = {"problem": None}
    monkeypatch.setattr(comfy_qwen_edit, "qwen_edit_files_problem", lambda *_a: said["problem"])
    return said


def test_a_qwen_edit_is_one_job_on_this_exact_picture(tmp_path, monkeypatch, qwen_files):
    _source(monkeypatch)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (840, 1220), "#223344").save(photo)

    compiled = _compile(tmp_path, photo, mode="qwen_edit", positive="make the bicycle red")

    [job] = compiled.records
    assert job.positive_prompt == "make the bicycle red" and job.negative_prompt == ""
    assert list(job.input_image_paths) == [str(photo)]
    assert (
        job.backend_options["image"]["model_profile"]
        == comfy_qwen_edit.QWEN_EDIT_PROFILE.reference()
    )
    assert (compiled.title, compiled.kind) == ("Edit with Qwen", "rework")
    assert any("The result is 832x1216" in line for line in compiled.lines)
    assert phone_settings_block(job.extra_metadata)["phone_settings"]["mode"] == "qwen_edit"
    assert _editor(compiled)["mode"] == "qwen_edit"
    compiled.require_current()


def test_a_qwen_edit_without_its_files_names_them_on_the_phone(
    tmp_path, photo, monkeypatch, qwen_files
):
    _source(monkeypatch)
    names = ", ".join(f"the file {'x' * 40}{n}.safetensors" for n in range(4))
    qwen_files["problem"] = f"ComfyUI does not have these Qwen edit files: {names}."
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, photo, mode="qwen_edit", positive="make it red")

    assert refused.value.detail == "setting_invalid"
    hint = refused.value.settings["hint"]
    assert "x0.safetensors" in hint and hint.endswith(" and more.") and len(hint) <= 200


@pytest.mark.parametrize(
    "settings, detail",
    [
        ({"negative": "blurry"}, "setting_invalid"),
        ({"steps": 30}, "setting_unknown"),
        ({"positive": "<lora:fox:1> red"}, "setting_invalid"),
        ({"positive": ""}, "prompt_required"),
    ],
)
def test_a_qwen_edit_takes_only_an_instruction(
    tmp_path, photo, monkeypatch, qwen_files, settings, detail
):
    _source(monkeypatch)

    assert _refused(tmp_path, photo, mode="qwen_edit", **{"positive": "red", **settings}) == detail


# -- edit with Klein --------------------------------------------------------------------------------------------------


@pytest.fixture
def klein_photo(tmp_path, monkeypatch):
    """A picture of a size Klein edits, on a PC whose engine in Settings is Forge."""

    monkeypatch.setattr(klein_edit_reprocess, "configured_image_backend_id", lambda: "forge_webui")
    path = tmp_path / "klein.png"
    Image.new("RGB", (768, 1024), "#223344").save(path)
    return path


def test_a_klein_edit_is_one_job_on_this_exact_picture(tmp_path, monkeypatch, klein_photo):
    _source(monkeypatch)

    compiled = _compile(tmp_path, klein_photo, mode="klein_edit", positive="make the bicycle red")

    [job] = compiled.records
    assert job.positive_prompt == "make the bicycle red" and job.negative_prompt == ""
    assert list(job.stage_chain_labels) == ["img2img"]
    assert list(job.input_image_paths) == [str(klein_photo)]
    assert job.backend_options["image"]["backend_id"] == "forge_webui"
    assert (compiled.title, compiled.kind, compiled.reprocess) == (
        "Edit with Klein",
        "rework",
        True,
    )
    assert any("4 steps, CFG 1.0" in line for line in compiled.lines)
    assert phone_settings_block(job.extra_metadata)["phone_settings"]["mode"] == "klein_edit"
    assert _editor(compiled)["mode"] == "klein_edit"
    assert _editor(compiled)["negative_editable"] is False
    compiled.require_current()


def _comparable(job) -> dict:
    """Everything a job runs with; its provenance (ids, the phone's note of its request) only by the edit it names."""

    found = job.to_dict()
    found["workload"].pop("metadata", None)
    [source] = job.extra_metadata["reprocess"]["source_items"]
    return {
        "kind": found["workload_kind"],
        "workload": found["workload"],
        "stages": found["stages"],
        "output": found["output_plan"],
        "picture": job.source.parent_artifact_id,
        "edit": dict(source["metadata"]["klein_single_reference_edit"]),
    }


def test_a_klein_edit_from_the_phone_is_the_job_the_pc_makes(tmp_path, monkeypatch, klein_photo):
    _source(monkeypatch)
    # The request the Review tab sends when its Klein box is checked (``ReviewTabFrame._reprocess``).
    app = _app()
    on_pc = prepare_review_batch(
        app,
        image_paths=[str(klein_photo)],
        stages=["img2img"],
        fallback_config=app.build_reprocess_config(["img2img"]),
        prompt_delta="make the bicycle red",
        negative_prompt_delta="",
        prompt_mode="replace",
        negative_prompt_mode="replace",
        batch_size=1,
        source_metadata_by_image=ReviewWorkflowAdapter.with_klein_edit_request({}, [klein_photo]),
        group_by_model=False,
    )
    assert not on_pc.blocked

    compiled = _compile(tmp_path, klein_photo, mode="klein_edit", positive="make the bicycle red")

    assert _comparable(compiled.records[0]) == _comparable(on_pc.jobs[0])


def test_a_klein_edit_takes_a_size_beyond_the_tested_ones(tmp_path, photo, monkeypatch):
    _source(monkeypatch)

    compiled = _compile(tmp_path, photo, mode="klein_edit", positive="make it red")  # 832x1216

    assert _editor(compiled)["mode"] == "klein_edit" and len(compiled.records) == 1


def test_a_picture_klein_cannot_take_is_refused_with_the_pcs_reason(
    tmp_path, monkeypatch, klein_photo
):
    _source(monkeypatch)
    Image.new("RGB", (830, 1216)).save(klein_photo)
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, klein_photo, mode="klein_edit", positive="make it red")

    assert refused.value.detail == "setting_invalid"
    hint = refused.value.settings["hint"]
    assert "size 830x1216 is not supported; the nearest is 832x1216" in hint
    assert hint.startswith(latest_klein_profile().display_name) and len(hint) <= 200


@pytest.mark.parametrize("size", [(768, 1024), (830, 1216)])
def test_a_klein_edit_never_changes_the_engine_by_itself(tmp_path, monkeypatch, klein_photo, size):
    _source(monkeypatch)
    Image.new("RGB", size).save(klein_photo)
    monkeypatch.setattr(klein_edit_reprocess, "configured_image_backend_id", lambda: "comfyui")
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, klein_photo, mode="klein_edit", positive="make it red")

    assert refused.value.detail == "setting_invalid"
    hint = refused.value.settings["hint"]
    assert "select the Forge WebUI runtime in settings first" in hint and len(hint) <= 200


@pytest.mark.parametrize(
    "settings, detail",
    [
        ({"negative": "blurry"}, "setting_invalid"),
        ({"steps": 30}, "setting_unknown"),
        ({"positive": "<lora:fox:1> red"}, "setting_invalid"),
        ({"positive": ""}, "prompt_required"),
    ],
)
def test_a_klein_edit_takes_only_an_instruction(
    tmp_path, monkeypatch, klein_photo, settings, detail
):
    _source(monkeypatch)
    asked = {"positive": "red", **settings}

    assert _refused(tmp_path, klein_photo, mode="klein_edit", **asked) == detail


@pytest.fixture
def phone(tmp_path, image, monkeypatch):
    _source(monkeypatch)
    found = _Phone(tmp_path, image)
    yield found
    found.ledger.close()


def test_prepare_shows_the_diff_and_confirm_admits_what_was_shown(phone):
    _, plain = phone.send({"step": "prepare"})
    assert plain.receipt["settings"]["action"] == "prompt_edit"
    assert _editor(plain.receipt["settings"])["positive"] == POSITIVE
    assert "result" not in plain.receipt
    prepared, edited = phone.send(
        {"step": "prepare", "settings": {"positive": "a red fox, in the snow"}}
    )
    summary = edited.receipt["action_summary"]
    assert summary["revision"] != plain.receipt["action_summary"]["revision"]
    assert (summary["title"], summary["job_count"], summary["queue_position"]) == (
        "Regenerate with your prompt",
        1,
        "last",
    )
    assert {change["key"] for change in summary["changes"]} == {"positive", "positive_removed"}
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
    assert not runs_next and compiled.records[0].positive_prompt == "a red fox, in the snow"
    assert compiled.records[0].seed == 1234
    assert compiled.provenance["name"] == "prompt_edit"
    assert compiled.provenance["settings"]["mode"] == "regenerate"


def test_a_request_made_while_the_pc_was_away_is_queued_on_arrival(phone):
    _, done = phone.send(
        {"step": "queue", "settings": {"mode": "rework", "positive": "a blue heron"}}
    )

    assert done.outcome == "applied", done
    [(compiled, _next)] = phone.admitted
    assert compiled.deferred and compiled.provenance["deferred"] is True
    assert compiled.records[0].positive_prompt == "a blue heron"
    assert done.receipt["action_summary"]["changes"]


def test_a_refused_edit_answers_with_its_own_code(phone):
    _, outcome = phone.send({"step": "prepare", "settings": {"positive": " "}})

    assert (outcome.outcome, outcome.reason) == ("refused", "action_unavailable")
    assert outcome.receipt["detail"] == "prompt_required"


def test_the_answers_to_an_edit_are_ones_the_gateway_takes(tmp_path, photo, phone):
    """``send`` checks each acknowledgement against the contract, the refusals with a sentence or a form too."""

    phone.image = photo
    _, form = phone.send({"step": "prepare", "settings": {"mode": "edit"}})
    assert form.receipt["detail"] == "prompt_required"
    assert _editor(form.receipt["settings"])["mode"] == "edit"
    _, fine = phone.send(
        {"step": "prepare", "settings": {"mode": "edit", "positive": "make the bicycle red"}}
    )
    assert fine.receipt["action_summary"]["title"] == "Edit with Ideogram 4.6"
    Image.new("RGB", (3000, 2000)).save(photo)
    _, large = phone.send({"step": "prepare", "settings": {"mode": "edit", "positive": "red"}})
    assert large.receipt["settings"]["hint"].startswith("The picture to edit is 3000x2000;")
