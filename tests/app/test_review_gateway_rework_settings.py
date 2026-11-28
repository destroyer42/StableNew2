"""PHONE-REWORK-KNOBS on the PC: the settings table, what reaches the executor, the summary and the provenance.

Hermetic: temporary images, the desktop's real reprocess-config builder over a fixed pack, the real Review img2img,
ADetailer and outpaint compilers. Nothing is admitted to a real queue and no backend is called; what a backend would
receive is read from the runner's own request and the WebUI backends' own config projection.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from src.app.review_gateway_actions import (
    REWORK_ACTIONS,
    ActionInput,
    ActionRefused,
    AppActionCompiler,
    GatewayActions,
    model_choice_id,
)
from src.app.review_gateway_protocol import (
    ADJUSTABLE_ACTIONS,
    ProtocolError,
    acknowledgement,
    parse_record,
    utc_text,
)
from src.app.review_gateway_settings import (
    PROMPT_EXTRA_MAX,
    SETTINGS,
    SETTINGS_VERSION,
    SettingError,
    change_line,
    clean,
    descriptors,
    effective_values,
    listed_samplers,
    recorded_values,
    unsafe_file_tag,
)
from src.app.review_gateway_store import SyncLedger
from src.app.site_phone_preview_host import PhonePreviewHost
from src.controller.app_controller import AppController
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.phone_settings_provenance import phone_settings_block, phone_settings_text
from src.pipeline.pipeline_runner import PipelineRunner
from tests.review_gateway_service.conftest import SCHEMA_PATH

PACK = {
    "cfg_scale": 6.5,
    "sampler_name": "DPM++ 2M",
    "steps": 31,
    "img2img": {"denoising_strength": 0.42, "steps": 22},
    "adetailer": {"adetailer_denoise": 0.31, "adetailer_steps": 17},
}
SAMPLERS = ["Euler", "Euler a", "DPM++ 2M"]
MODELS = ["sdxl", "other_sdxl"]
NESTED = {
    "model": "sdxl",
    "prompt": "a lighthouse",
    "negative_prompt": "blurry",
    "job_id": "parent",
    "config": {
        "seed": 1234,
        "adetailer": {"adetailer_hands_steps": 9, "adetailer_hands_denoise": 0.4},
    },
}
BASELINES = {"bare": {"model": "sdxl", "prompt": "a lighthouse"}, "recorded": NESTED}
ACTIONS = ("fix_face", "fix_hands", "fix_both", "another_model", "aspect_ratio")


@pytest.fixture(autouse=True)
def _hermetic_edits(tmp_path, monkeypatch):
    from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
    from src.image_backends import masked_inpaint
    from src.pipeline import image_edit_inputs

    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: tmp_path / "state" / "edit_inputs"
    )
    monkeypatch.setattr(
        masked_inpaint,
        "RegistryFamilyLookup",
        lambda: lambda name: CompatibilityProfile(
            CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ()
        )
        if name in MODELS
        else None,
    )


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "#223344").save(path)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _app(baseline, samplers=SAMPLERS):
    controller = SimpleNamespace(
        override_pack_config_enabled=False,
        _get_selected_pack=lambda: SimpleNamespace(name="p", config=json.loads(json.dumps(PACK))),
        _append_log=lambda _text: None,
    )
    return SimpleNamespace(
        _is_shutting_down=False,
        _ui_dispatch=lambda callback: callback(),
        _build_reprocess_config=lambda stages: AppController._build_reprocess_config(
            controller, stages
        ),
        _extract_reprocess_baseline_from_image=lambda path: json.loads(json.dumps(baseline)),
        app_state=SimpleNamespace(
            resources={"models": MODELS, "samplers": list(samplers)},
            adetailer_detectors=["face_yolov8n.pt", "hand_yolov8n.pt"],
        ),
    )


def _compiler(tmp_path, baseline=NESTED, samplers=SAMPLERS):
    host = PhonePreviewHost(_app(baseline, samplers), Mock(), tmp_path / "records.jsonl")
    return AppActionCompiler(host, repository=None, output_root=tmp_path)


def _options(action, **settings):
    choice = {"another_model": model_choice_id("other_sdxl"), "aspect_ratio": "2x3"}.get(action, "")
    return ActionInput(choice, "", tuple(sorted(settings.items())))


def _compile(compiler, action, image, **settings):
    return compiler.compile(action, image, _digest(image), (), _options(action, **settings))


def _sent_to_the_backend(record) -> dict:
    """The executor config of the job's one stage, through the runner's request and the WebUI projection."""

    [stage] = record.stage_chain
    config = PipelineRunner._stage_config_for_njr(record, stage.stage_type)
    seen = []

    class Backend:
        def execute(self, _pipeline, request):
            seen.append(request)

    runner = SimpleNamespace(_image_backends={"forge_webui": Backend()}, _pipeline=None)
    PipelineRunner._execute_image_backend(
        runner,
        backend_id="forge_webui",
        stage_name=stage.stage_type,
        njr=record,
        stage_config=config,
        run_dir=Path("."),
        input_image_path=None,
        image_name="x",
        prompt=record.positive_prompt,
        negative_prompt=record.negative_prompt,
        cancel_token=None,
        selected_model=PipelineRunner._selected_stage_model(stage.stage_type, config, njr=record),
        selected_vae=None,
    )
    return WebUIFamilyImageBackend._stage_executor_config(seen[0])


# What the executor reads for each setting (``Pipeline.run_img2img_stage`` and ``run_adetailer``), and its own default.
_EXECUTOR_KEYS = {
    "denoise": ("denoising_strength", 0.3),
    "cfg": ("cfg_scale", 7.0),
    "steps": ("steps", 15),
    "sampler": ("sampler_name", ""),
    "seed": ("seed", -1),
    "ad_denoise": ("adetailer_denoise", 0.32),
    "ad_cfg": ("adetailer_cfg", 5.5),
    "ad_steps": ("adetailer_steps", 14),
    "ad_confidence": ("adetailer_confidence", 0.35),
    "ad_hands_denoise": ("adetailer_hands_denoise", 0.25),
    "ad_hands_cfg": ("adetailer_hands_cfg", 5.0),
    "ad_hands_steps": ("adetailer_hands_steps", 12),
    "ad_hands_confidence": ("adetailer_hands_confidence", 0.30),
}


def _executor_values(action, record) -> dict:
    config = _sent_to_the_backend(record)
    return {
        item.key: config.get(*_EXECUTOR_KEYS[item.key])
        for item in SETTINGS[action]
        if item.kind != "text"
    }


def _frozen(monkeypatch):
    """Deterministic ids and time, so two compiles of the same request can be compared byte for byte."""

    counter = itertools.count(1)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(counter)))
    monkeypatch.setattr("time.time", lambda: 1_800_000_000.0)
    return lambda: monkeypatch.setattr(
        uuid, "uuid4", lambda c=itertools.count(1): uuid.UUID(int=next(c))
    )


def _snapshot(record) -> bytes:
    return json.dumps(record.to_queue_snapshot(), sort_keys=True).encode()


# -- the table and the untouched form ---------------------------------------------------------------------------------


def test_the_adjustable_actions_are_exactly_the_rework_actions():
    assert set(SETTINGS) == set(ADJUSTABLE_ACTIONS) == set(REWORK_ACTIONS)


@pytest.mark.parametrize("name", BASELINES)
@pytest.mark.parametrize("action", ACTIONS)
def test_an_untouched_form_compiles_todays_job_byte_for_byte(
    tmp_path, monkeypatch, image, action, name
):
    compiler = _compiler(tmp_path, BASELINES[name])
    host = compiler._host
    restart = _frozen(monkeypatch)
    today = {
        "fix_face": lambda: host.compile_gateway_fix(image, _digest(image), face=True, hands=False),
        "fix_hands": lambda: host.compile_gateway_fix(
            image, _digest(image), face=False, hands=True
        ),
        "fix_both": lambda: host.compile_gateway_fix(image, _digest(image), face=True, hands=True),
        "another_model": lambda: host.compile_gateway_img2img(
            image, _digest(image), model="other_sdxl"
        ),
        "aspect_ratio": lambda: host.compile_gateway_outpaint(image, _digest(image), ratio=(2, 3)),
    }[action]
    [expected] = today().records

    restart()
    untouched = _compile(compiler, action, image)
    assert _snapshot(untouched.records[0]) == _snapshot(expected)
    assert untouched.changes == () and untouched.settings == {}
    assert not phone_settings_block(untouched.records[0].extra_metadata)

    # Sending every value back as it already is changes nothing either.
    shown = {
        item["key"]: item["default"]
        for item in untouched.adjustable["settings"]
        if item["kind"] in ("number", "integer", "seed", "text") and "default" in item
    }
    inside = {
        key: value
        for key, value in shown.items()
        if (spec := next(s for s in SETTINGS[action] if s.key == key)).minimum is None
        or spec.minimum <= value <= spec.maximum
    }
    restart()
    same = _compile(compiler, action, image, **inside)
    assert _snapshot(same.records[0]) == _snapshot(expected)
    assert same.changes == ()


@pytest.mark.parametrize("name", BASELINES)
@pytest.mark.parametrize("action", ACTIONS)
def test_the_defaults_shown_are_what_the_executor_receives(tmp_path, image, action, name):
    compiled = _compile(_compiler(tmp_path, BASELINES[name]), action, image)
    [job] = compiled.records

    sent = _executor_values(action, job)
    found = effective_values(action, job)
    assert found == pytest.approx(sent) if action.startswith("fix") else found == sent
    shown = {item["key"]: item for item in compiled.adjustable["settings"]}
    assert compiled.adjustable["settings_version"] == SETTINGS_VERSION
    for key, value in sent.items():
        if key == "seed":
            assert shown[key]["default"] == "keep"
            assert shown[key]["default_label"] == ("random" if value == -1 else str(value))
        else:
            assert shown[key]["default"] == value


def test_a_value_recorded_on_the_image_is_the_default_for_that_image(tmp_path, image):
    compiled = _compile(_compiler(tmp_path), "fix_hands", image)
    shown = {item["key"]: item.get("default") for item in compiled.adjustable["settings"]}

    assert shown["ad_hands_steps"] == 9 and shown["ad_hands_denoise"] == 0.4
    assert shown["ad_hands_cfg"] == 5.0


# -- each key applies -------------------------------------------------------------------------------------------------

_NEW = {
    "denoise": 0.55,
    "cfg": 9.0,
    "steps": 44,
    "sampler": "Euler a",
    "seed": 99,
    "ad_denoise": 0.5,
    "ad_cfg": 8.0,
    "ad_steps": 33,
    "ad_confidence": 0.2,
    "ad_hands_denoise": 0.6,
    "ad_hands_cfg": 9.5,
    "ad_hands_steps": 21,
    "ad_hands_confidence": 0.15,
}


@pytest.mark.parametrize("name", BASELINES)
@pytest.mark.parametrize(
    "action, key",
    [(action, item.key) for action in ACTIONS for item in SETTINGS[action] if item.kind != "text"],
)
def test_each_setting_reaches_the_executor_and_nothing_else_moves(
    tmp_path, image, action, key, name
):
    compiler = _compiler(tmp_path, BASELINES[name])
    [before] = _compile(compiler, action, image).records
    changed = _compile(compiler, action, image, **{key: _NEW[key]})
    [after] = changed.records

    old, new = _executor_values(action, before), _executor_values(action, after)
    assert new[key] == _NEW[key]
    assert {k: v for k, v in new.items() if k != key} == {k: v for k, v in old.items() if k != key}
    assert after.positive_prompt == before.positive_prompt
    assert phone_settings_block(after.extra_metadata)["phone_settings"] == {key: _NEW[key]}
    assert [entry["key"] for entry in changed.changes] == [key]


@pytest.mark.parametrize("action", ["another_model", "aspect_ratio"])
def test_words_are_added_to_the_prompt_only(tmp_path, image, action):
    compiler = _compiler(tmp_path)
    [before] = _compile(compiler, action, image).records
    changed = _compile(compiler, action, image, prompt_extra="  golden\n hour\t<b>x</b> ")
    [after] = changed.records

    assert after.positive_prompt == f"{before.positive_prompt}, golden hour <b>x</b>"
    assert after.negative_prompt == before.negative_prompt
    assert after.output_plan == before.output_plan
    assert list(after.input_image_paths) and after.stage_chain_labels == before.stage_chain_labels
    assert changed.changes == (
        {"key": "prompt_extra", "label": "Add to prompt", "from": "", "to": "golden hour <b>x</b>"},
    )


def test_a_random_seed_asks_the_backend_for_a_new_one(tmp_path, image):
    changed = _compile(_compiler(tmp_path), "another_model", image, seed="random")

    assert _executor_values("another_model", changed.records[0])["seed"] == -1
    assert [change_line(entry) for entry in changed.changes] == ["Seed 1234 → random"]


def test_the_summary_line_reads_original_to_new(tmp_path, image):
    changed = _compile(_compiler(tmp_path), "another_model", image, denoise=0.55)

    assert changed.changes == (
        {"key": "denoise", "label": "Denoise", "from": "0.42", "to": "0.55"},
    )
    assert changed.lines[0].endswith("at denoise 0.55.")


# -- clamping and refusals --------------------------------------------------------------------------------------------


def test_a_value_outside_its_bounds_is_clamped_and_says_so(tmp_path, image):
    changed = _compile(_compiler(tmp_path), "another_model", image, steps=500, cfg=-3, denoise=7)
    values = _executor_values("another_model", changed.records[0])

    assert (values["steps"], values["cfg"]) == (80, 1)
    assert values["denoise"] == 1.0
    assert [change_line(entry) for entry in changed.changes] == [
        "Denoise 0.42 → 1 (clamped)",
        "CFG 6.5 → 1 (clamped)",
        "Steps 22 → 80 (clamped)",
    ]
    assert {entry["note"] for entry in changed.changes} == {"clamped"}


def test_numbers_too_large_for_a_float_and_long_text_are_clamped():
    values, clamped = clean(
        "another_model",
        {"cfg": 10**30, "seed": 10**30, "prompt_extra": "x" * 900},
    )

    assert values["cfg"] == 15.0 and values["seed"] == 4_294_967_295
    assert len(values["prompt_extra"]) == PROMPT_EXTRA_MAX
    assert clamped == {"cfg", "seed", "prompt_extra"}


def test_values_asking_for_todays_behaviour_are_dropped():
    assert clean("another_model", {"seed": "keep", "prompt_extra": " \n "}) == ({}, frozenset())
    assert clean("another_model", {"seed": -1}) == ({"seed": "random"}, frozenset())


@pytest.mark.parametrize(
    "action, requested, code",
    [
        ("another_model", {"ad_denoise": 0.4}, "setting_unknown"),
        ("fix_face", {"denoise": 0.4}, "setting_unknown"),
        ("fix_face", {"ad_hands_steps": 20}, "setting_unknown"),
        ("another_model", {"output_dir": "x"}, "setting_unknown"),
        ("another_model", {"denoise": "0.5"}, "setting_invalid"),
        ("another_model", {"denoise": True}, "setting_invalid"),
        ("another_model", {"denoise": float("nan")}, "setting_invalid"),
        ("another_model", {"steps": 20.5}, "setting_invalid"),
        ("another_model", {"seed": "next"}, "setting_invalid"),
        ("another_model", {"seed": 1.5}, "setting_invalid"),
        ("another_model", {"prompt_extra": 3}, "setting_invalid"),
        ("another_model", {"sampler": "..\\..\\evil"}, "setting_invalid"),
        ("another_model", {"sampler": "Not listed"}, "setting_invalid"),
        ("more_like_this", {"denoise": 0.4}, "setting_unknown"),
    ],
)
def test_an_unknown_key_or_a_wrong_value_is_refused(action, requested, code):
    with pytest.raises(SettingError) as refused:
        clean(action, requested, samplers=SAMPLERS)
    assert refused.value.code == code


def test_a_sampler_not_in_the_live_list_is_refused_and_an_unloaded_list_waits(tmp_path, image):
    with pytest.raises(SettingError):
        _compile(_compiler(tmp_path), "another_model", image, sampler="Heun")
    with pytest.raises(ActionRefused) as waits:
        _compile(_compiler(tmp_path, samplers=()), "another_model", image, sampler="Euler")
    assert waits.value.detail == "app_busy"
    # Without the setting, an unloaded sampler list changes nothing.
    compiled = _compile(_compiler(tmp_path, samplers=()), "another_model", image)
    assert [item["key"] for item in compiled.adjustable["settings"]] == [
        "denoise",
        "cfg",
        "steps",
        "seed",
        "prompt_extra",
    ]


def test_a_corrupt_current_value_is_left_out_of_what_the_phone_is_sent():
    shown = descriptors(
        "another_model",
        samplers=SAMPLERS,
        defaults={"denoise": float("inf"), "cfg": float("nan"), "steps": 10**40, "seed": "x" * 90},
    )

    entries = {item["key"]: item for item in shown["settings"]}
    assert all("default" not in entries[key] for key in ("denoise", "cfg", "steps", "sampler"))
    assert entries["seed"]["default_label"] == "random"
    _schema_check("action_settings", shown)
    json.dumps(shown, allow_nan=False)


def test_listed_samplers_are_bounded_plain_names():
    assert listed_samplers(["Euler", "", "Euler", "a\\b", "x" * 200, "tab\there"]) == ("Euler",)


# -- provenance -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("action", ACTIONS)
def test_the_job_records_what_was_changed_and_replay_keeps_it(tmp_path, image, action):
    from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent

    key = "ad_denoise" if action.startswith("fix") else "denoise"
    key = "ad_hands_denoise" if action == "fix_hands" else key
    [job] = _compile(_compiler(tmp_path), action, image, **{key: 0.7}).records

    recorded = phone_settings_block(job.extra_metadata)
    assert recorded["phone_settings"] == {key: 0.7}
    assert recorded["phone_settings_version"] == SETTINGS_VERSION
    assert "→ 0.7" in phone_settings_text(job.extra_metadata)
    replayed = compile_replay_intent(ReplayIntent(job))
    assert phone_settings_block(replayed.extra_metadata) == recorded
    assert _executor_values(action, replayed)[key] == 0.7


def test_the_stage_manifest_and_more_info_carry_the_changes(tmp_path):
    from src.pipeline.executor import Pipeline
    from src.review.output_info import OutputDescriber, info_rows

    metadata = {
        "phone_settings": {"denoise": 0.55},
        "phone_settings_version": 1,
        "phone_settings_changes": ["Denoise 0.42 → 0.55"],
    }
    pipeline = Pipeline.__new__(Pipeline)
    pipeline._current_job_id = None
    pipeline._current_pack_block = None
    PipelineRunner._stamp_run_identity(
        SimpleNamespace(_pipeline=pipeline, _job_output_names=None),
        SimpleNamespace(job_id="j", extra_metadata=metadata, to_queue_snapshot=dict),
    )
    manifest = tmp_path / "manifests" / "x.json"
    pipeline._write_manifest_file(manifest_path=manifest, metadata={"stage": "img2img"})

    written = json.loads(manifest.read_text(encoding="utf-8"))
    assert written["phone_settings"] == {"denoise": 0.55}
    assert written["phone_settings_version"] == 1

    repository = SimpleNamespace(
        get_job=lambda _id: SimpleNamespace(
            snapshot={"normalized_job": {"provenance": {"metadata": metadata}}}
        )
    )
    output = tmp_path / "out.png"
    Image.new("RGB", (8, 8)).save(output)
    describer = OutputDescriber(repository)
    describer._job = lambda _id: repository.get_job("j").snapshot["normalized_job"]
    info = describer.describe(output, kind="image")
    assert info["phone_settings"] == "Denoise 0.42 → 0.55"
    assert ("Phone settings", "Denoise 0.42 → 0.55") in info_rows(info)


# -- file tags in phone words ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "words",
    [
        "<lora:sub/name:0.8>",
        "<lora:sub\\name:0.8>",
        "<lora:..:1>",
        "<lora:a..b:1>",
        "<lora:/etc/passwd:1>",
        "<lora:C:\\models\\x:1>",
        "<lora:C:relative:1>",
        "<embedding:../x>",
        "<Embedding : \\\\server\\share>",
        "<lyco:/x:1>",
        "<hypernet:../x:1>",
        "<lora:x\x00y:1>",
        "<lora:x\ny:1>",
        "soft light <lora:ok:1> <lora:../no:1>",
        "<lora:unterminated/path",
    ],
)
def test_a_file_tag_that_could_name_more_than_one_inventory_item_is_refused(words):
    assert unsafe_file_tag(words)
    with pytest.raises(SettingError) as refused:
        clean("another_model", {"prompt_extra": words})
    assert refused.value.code == "setting_invalid"


@pytest.mark.parametrize(
    "words",
    [
        "<lora:soft_skin:0.8>",
        "<lora:soft skin v2.1:1:0.5>",
        "<lora:a:0.8>",
        "<embedding:easy-negative>",
        "black and/or white, 16:9, C:\\ and .. outside a tag",
        "(golden hour:1.2) <b>/</b>",
    ],
)
def test_ordinary_tags_and_words_are_untouched(words):
    assert not unsafe_file_tag(words)
    assert clean("another_model", {"prompt_extra": words})[0]["prompt_extra"] == " ".join(
        words.split()
    )


@pytest.mark.parametrize("action", ["prompt_tweak", "make_video", "continue_clip"])
def test_the_other_phone_words_are_held_to_the_same_rule(tmp_path, image, action):
    compiler = _compiler(tmp_path)

    with pytest.raises(ActionRefused) as refused:
        compiler.compile(
            action, image, _digest(image), (1,), ActionInput(text="<lora:..\\..\\x:1> turn")
        )
    assert refused.value.detail == "setting_invalid"


def test_a_gateway_without_the_feature_gets_a_detail_it_knows():
    from src.app.review_gateway_sync import ReviewGatewaySync

    older = SimpleNamespace(_gateway_features=frozenset())

    for detail in ("setting_invalid", "setting_unknown"):
        assert ReviewGatewaySync._for_gateway(older, {"detail": detail}) == {
            "detail": "compile_failed"
        }
    assert ReviewGatewaySync._for_gateway(older, {"detail": "no_change"}) == {"detail": "no_change"}


# -- the intent, the summary and the answers --------------------------------------------------------------------------


def _raw(params, action="another_model"):
    return {
        "record_id": str(uuid.uuid4()),
        "idempotency_key": uuid.uuid4().hex,
        "device_id": "phone-device-01",
        "created_at": utc_text(datetime.now(UTC)),
        "target": {"library_id": "a" * 32, "sha256": "b" * 64},
        "kind": "action_request",
        "action_request": {"action": action, "params": params},
    }


def test_the_codec_takes_settings_only_where_they_mean_something():
    request = parse_record(
        _raw({"step": "prepare", "settings": {"steps": 30, "denoise": 0.5, "seed": "random"}})
    ).action_request
    assert request.settings == (("denoise", 0.5), ("seed", "random"), ("steps", 30))
    assert parse_record(_raw({"step": "prepare", "settings": {}})).action_request.settings == ()


@pytest.mark.parametrize(
    "params, action",
    [
        ({"step": "prepare", "settings": {"denoise": 0.5}}, "more_like_this"),
        ({"step": "prepare", "settings": {"denoise": 0.5}}, "make_video"),
        (
            {
                "step": "confirm",
                "prepared_record": str(uuid.uuid4()),
                "summary_revision": "a" * 64,
                "settings": {"denoise": 0.5},
            },
            "another_model",
        ),
        ({"step": "prepare", "settings": [1]}, "another_model"),
        ({"step": "prepare", "settings": {"denoise": None}}, "another_model"),
        ({"step": "prepare", "settings": {"denoise": True}}, "another_model"),
        ({"step": "prepare", "settings": {"denoise": {"a": 1}}}, "another_model"),
        ({"step": "prepare", "settings": {"Bad Key": 1}}, "another_model"),
        ({"step": "prepare", "settings": {"x" * 41: 1}}, "another_model"),
        ({"step": "prepare", "settings": {f"k{i}": 1 for i in range(17)}}, "another_model"),
        ({"step": "prepare", "settings": {"prompt_extra": "x" * 1001}}, "another_model"),
        ({"step": "prepare", "settings": {"seed": 2**70}}, "another_model"),
    ],
)
def test_the_codec_refuses_misplaced_or_unbounded_settings(params, action):
    with pytest.raises(ProtocolError):
        parse_record(_raw(params, action))


_DENOISE = {"key": "denoise", "label": "Denoise", "from": "0.42", "to": "0.55"}


class _Phone:
    """A phone's requests against ``GatewayActions`` over the real application compiler; admission is recorded."""

    def __init__(self, tmp_path, image, samplers=SAMPLERS) -> None:
        self.image = image
        self.ledger = SyncLedger(tmp_path / "ledger.sqlite3")
        self.admitted: list = []
        self.compiler = _compiler(tmp_path, samplers=samplers)
        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            lambda _owner, _receipt, compiled, _warnings, _next: self.admitted.append(compiled)
            or [record.job_id for record in compiled.records],
            owner_of=lambda device: device,
        )

    def send(self, params, action="another_model"):
        raw = _raw({**params}, action)
        raw["target"] = {"library_id": "a" * 32, "sha256": _digest(self.image)}
        record = parse_record(raw)
        outcome = self.actions.handle(record, self.image)
        if outcome.outcome != "in_progress":  # a waiting request is answered later
            acknowledgement(
                record.record_id,
                outcome.outcome,
                reason_code=outcome.reason,
                receipt=outcome.receipt,
            )
        return record, outcome

    def prepare(self, **settings):
        params = {"step": "prepare", "choice": model_choice_id("other_sdxl")}
        if settings:
            params["settings"] = settings
        return self.send(params)

    def confirm(self, prepared, revision):
        return self.send(
            {"step": "confirm", "prepared_record": prepared.record_id, "summary_revision": revision}
        )


@pytest.fixture
def phone(tmp_path, image):
    found = _Phone(tmp_path, image)
    yield found
    found.ledger.close()


def _schema_check(name, payload):
    from jsonschema import Draft202012Validator

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator({"$defs": schema["$defs"], "$ref": f"#/$defs/{name}"}).validate(payload)


def test_a_changed_setting_gives_a_new_revision_and_confirm_admits_what_was_shown(phone):
    _, plain = phone.prepare()
    _, again = phone.prepare()
    prepared, changed = phone.prepare(denoise=0.55)
    revision = plain.receipt["action_summary"]["revision"]

    assert again.receipt["action_summary"]["revision"] == revision
    assert changed.receipt["action_summary"]["revision"] != revision
    assert "changes" not in plain.receipt["action_summary"]
    assert changed.receipt["action_summary"]["changes"] == [_DENOISE]
    assert plain.receipt["settings"]["settings"][0]["default"] == 0.42
    # The defaults shown stay the image's own, not the values just asked for.
    assert changed.receipt["settings"]["settings"][0]["default"] == 0.42
    _schema_check("action_settings", changed.receipt["settings"])
    _schema_check("action_summary", changed.receipt["action_summary"])

    _, confirmed = phone.confirm(prepared, changed.receipt["action_summary"]["revision"])
    assert confirmed.outcome == "applied", confirmed
    [compiled] = phone.admitted
    assert phone_settings_block(compiled.records[0].extra_metadata)["phone_settings"] == {
        "denoise": 0.55
    }


def test_a_refused_setting_answers_with_its_own_code(phone):
    for settings, detail in (
        ({"upscale": 2}, "setting_unknown"),
        ({"denoise": "much"}, "setting_invalid"),
    ):
        _, outcome = phone.prepare(**settings)
        assert (outcome.outcome, outcome.reason) == ("refused", "action_unavailable")
        assert outcome.receipt["detail"] == detail
    assert not phone.admitted


def test_a_queued_request_applies_its_settings_and_waits_for_an_unloaded_sampler_list(
    tmp_path, image
):
    params = {
        "step": "queue",
        "choice": model_choice_id("other_sdxl"),
        "settings": {"sampler": "Euler", "steps": 900},
    }
    away = _Phone(tmp_path, image, samplers=())
    _, waiting = away.send(params)
    assert waiting.outcome == "in_progress" and not away.admitted
    away.ledger.close()

    back = _Phone(tmp_path, image)
    _, done = back.send(params)
    assert done.outcome == "applied", done
    assert done.receipt["action_summary"]["changes"] == [
        {"key": "steps", "label": "Steps", "from": "22", "to": "80", "note": "clamped"},
        {"key": "sampler", "label": "Sampler", "from": "DPM++ 2M", "to": "Euler"},
    ]
    assert phone_settings_block(back.admitted[0].records[0].extra_metadata)["phone_settings"] == {
        "steps": 80,
        "sampler": "Euler",
    }
    back.ledger.close()


# -- what the source picture was made with (PHONE-CONTROL 5.5) ------------------------------------------------------


def _payload(*stages) -> dict:
    """Embedded metadata of a picture made by ``stages``, oldest first, as the executor records them."""

    *history, current = stages
    return {"stage_history": list(history), "stage_manifest": current}


def _stage(name, seed=None, **config) -> dict:
    return {"stage": name, "config": config, **({"seeds": {"final_seed": seed}} if seed else {})}


_FACE_PASS = {
    "ad_tab_enable": True,
    "ad_denoising_strength": 0.22,
    "ad_cfg_scale": 6,
    "ad_steps": 14,
    "ad_confidence": 0.4,
}
_MADE = _payload(
    _stage(
        "txt2img",
        4242,
        steps=33,
        cfg_scale=7.5,
        sampler_name="Euler a",
        denoising_strength=0.7,
    ),
    _stage(
        "adetailer",
        steps=9,
        alwayson_scripts={
            "ADetailer": {"args": [True, False, _FACE_PASS, {"ad_tab_enable": False}]}
        },
    ),
    _stage("upscale", steps=1),
)


def test_the_pictures_own_values_come_from_the_stage_that_made_it():
    # Not the upscale or ADetailer pass after it; a txt2img denoise is not an img2img strength.
    assert recorded_values("another_model", _MADE) == {
        "cfg": 7.5,
        "steps": 33,
        "sampler": "Euler a",
        "seed": 4242,
    }
    assert recorded_values("fix_both", _MADE) == {
        "ad_denoise": 0.22,
        "ad_cfg": 6,
        "ad_steps": 14,
        "ad_confidence": 0.4,
    }  # the hand pass did not run
    reworked = _payload(
        _stage("txt2img", steps=33), _stage("img2img", steps=20, denoising_strength=0.35)
    )
    assert recorded_values("aspect_ratio", reworked) == {"denoise": 0.35, "steps": 20}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"stage_history": "x", "stage_manifest": 3},
        _payload(_stage("txt2img", steps="many", cfg_scale=True, sampler_name=7)),
        _payload(
            {"stage": "adetailer", "config": {"alwayson_scripts": {"ADetailer": {"args": 1}}}}
        ),
    ],
)
def test_odd_metadata_records_nothing(payload):
    assert recorded_values("another_model", payload) == {}
    assert recorded_values("fix_face", payload) == {}


def test_a_prepare_says_what_this_picture_was_made_with(tmp_path, image):
    from src.utils.image_metadata import build_contract_kv, write_image_metadata

    assert write_image_metadata(
        image, build_contract_kv(_MADE, job_id="parent", run_id="run", stage="upscale")
    )
    phone = _Phone(tmp_path, image)
    try:
        prepared, outcome = phone.prepare(denoise=0.55)
        summary = outcome.receipt["action_summary"]
        resolved = summary["settings_resolved"]
        _schema_check("action_summary", summary)

        # The picture's own values, which are not what the PC would use (the desktop's 22 steps).
        assert resolved["steps"] == {"value": 33, "source": "recorded"}
        assert resolved["seed"] == {"value": 4242, "source": "recorded"}
        assert resolved["sampler"] == {"value": "Euler a", "source": "recorded"}
        # It recorded no img2img strength: what the PC will use, and from where.
        assert resolved["denoise"] == {"value": 0.42, "source": "desktop"}
        defaults = {
            item["key"]: item.get("default") for item in outcome.receipt["settings"]["settings"]
        }
        assert defaults["steps"] == 22
        assert summary["changes"] == [_DENOISE]
        _, confirmed = phone.confirm(prepared, summary["revision"])
        assert confirmed.outcome == "applied", confirmed
    finally:
        phone.ledger.close()


def test_a_backend_default_is_named_as_one(tmp_path, image):
    compiled = _compile(_compiler(tmp_path, BASELINES["bare"]), "fix_hands", image)

    assert compiled.resolved["ad_hands_cfg"] == {"value": 5.0, "source": "default"}


# -- the catalog and an older gateway -----------------------------------------------------------------------------------


def test_the_catalog_lists_the_settings_without_values_and_keeps_the_last_sampler_list(tmp_path):
    from src.app.review_gateway_catalog import ChoiceCatalog

    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    samplers = list(SAMPLERS)
    catalog = ChoiceCatalog(
        ledger,
        models=lambda: MODELS,
        warning_of=lambda _name: None,
        video=lambda: "",
        samplers=lambda: samplers,
    )
    try:
        payload = catalog.payload()
        _schema_check("choice_catalog", payload)
        assert payload["settings_version"] == SETTINGS_VERSION
        assert [entry["action"] for entry in payload["actions"]] == list(SETTINGS)
        another = next(e for e in payload["actions"] if e["action"] == "another_model")
        assert [item["key"] for item in another["settings"]] == [
            "denoise",
            "cfg",
            "steps",
            "sampler",
            "seed",
            "prompt_extra",
        ]
        assert another["settings"][3]["choices"] == [
            {"id": name, "label": name, "warnings": []} for name in SAMPLERS
        ]
        assert all(
            "default" not in item
            for entry in payload["actions"]
            for item in entry["settings"]
            if item["kind"] in ("number", "integer", "choice")
        )
        samplers.clear()
        assert catalog.payload()["actions"] == payload["actions"]
    finally:
        ledger.close()


def test_a_gateway_without_the_feature_is_sent_none_of_it():
    from src.app.review_gateway_sync import SETTINGS_FEATURE, ReviewGatewaySync

    receipt = {
        "settings": descriptors("fix_face"),
        "action_summary": {"revision": "a" * 64, "changes": ["x"]},
        "job_ids": ["1"],
    }
    receipt["action_summary"]["settings_resolved"] = {"denoise": {"value": 1, "source": "default"}}
    older = SimpleNamespace(_gateway_features=frozenset({"deferred_actions"}))
    newer = SimpleNamespace(_gateway_features=frozenset({SETTINGS_FEATURE}))

    assert ReviewGatewaySync._for_gateway(older, receipt) == {
        "action_summary": {"revision": "a" * 64},
        "job_ids": ["1"],
    }
    assert ReviewGatewaySync._for_gateway(newer, receipt) == receipt
    assert ReviewGatewaySync._for_gateway(older, {}) == {}


def test_item_info_carries_the_changes_only_to_a_gateway_that_takes_them(tmp_path):
    from src.app.review_gateway_protocol import _info
    from src.app.review_gateway_publish import GatewayPublisher

    assert _info({"phone_settings": "Denoise 0.42 → 0.55"}) == {
        "phone_settings": "Denoise 0.42 → 0.55"
    }
    publisher = SimpleNamespace(
        _info_of=lambda _path, _item: {"model": "SDXL", "phone_settings": "Denoise 0.4 → 0.5"}
    )
    for features, expected in (
        ({"item_info"}, False),
        ({"item_info", "rework_settings"}, True),
    ):
        found = GatewayPublisher._info(
            publisher, SimpleNamespace(features=features), tmp_path / "a.png", None
        )
        assert ("phone_settings" in found) is expected
