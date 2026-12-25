"""KLEIN-COMFY-PACKS: a model that only ComfyUI runs keeps its prompt packs while the picture engine is Automatic."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.app.phone_control import pack_fit
from src.app.phone_control.sections_packs import read_pack
from src.controller.app_controller_services.pack_run_size import PackRunSize
from src.gui.views.prompt_tab_frame_v2 import PromptTabFrame
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_CFG,
    KLEIN_COMFY_MODEL_NAME,
    KLEIN_COMFY_SAMPLER,
    KLEIN_COMFY_SCHEDULER,
    KLEIN_COMFY_STEPS,
    NAG_MAX_TEXT_CHARS,
)
from src.image_backends.image_backend_types import (
    new_job_image_backend_id,
    normalize_image_backend_options,
)
from src.image_backends.model_policy import resolve_model_policy
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_packs import write_pack
from tests.controller.test_site_phone_admission import native  # noqa: F401 - fixture
from tests.helpers.review_gateway_fakes import validate_def

NEGATIVE = "crowds of people"
ROWS = [{"text": "a paper lantern on a lake", "negative": NEGATIVE}]
#: A pack saved for this model holds its fixed sampling.
SETTINGS = {
    "model": KLEIN_COMFY_MODEL_NAME,
    "width": 1024,
    "height": 1024,
    "steps": KLEIN_COMFY_STEPS,
    "cfg_scale": KLEIN_COMFY_CFG,
    "sampler_name": KLEIN_COMFY_SAMPLER,
    "scheduler": KLEIN_COMFY_SCHEDULER,
}


@pytest.fixture(autouse=True)
def automatic_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.api.webui_runtime_identity.load_backend_settings",
        lambda *_args, **_kwargs: {"image_backend_default": "automatic"},
    )
    monkeypatch.setattr(
        "src.image_backends.comfy_klein_graphs.require_klein_comfy_files", lambda profile: None
    )


def pack_of(folder, rows, preset=None):
    path = write_pack(folder, name="lanterns", rows=rows)
    if preset is not None:
        document = json.loads(path.read_text(encoding="utf-8"))
        document["preset_data"] = preset
        path.write_text(json.dumps(document), encoding="utf-8")
    found = read_pack(PromptPackInfo("lanterns", path, ""))
    assert found is not None
    return found


def phone_fit(pack, global_negative: str = "") -> dict:
    words = {"negative_enabled": bool(global_negative), "negative_text": global_negative}
    host = SimpleNamespace(
        gateway_resources=lambda: {"models": [KLEIN_COMFY_MODEL_NAME]},
        global_prompt_policy=lambda: words,
    )
    context = SimpleNamespace(host=host, app=None)
    body, _ = pack_fit.fit_body(context, [pack], resolver=None)
    (fit,) = body["packs"][0]["fits"].values()
    return fit


def test_new_job_engine_is_the_one_job_construction_stamps() -> None:
    for name in (KLEIN_COMFY_MODEL_NAME, "juggernaut.safetensors"):
        stamped = normalize_image_backend_options({}, model_name=name)["image"]["backend_id"]
        assert new_job_image_backend_id(name) == stamped
    assert new_job_image_backend_id(KLEIN_COMFY_MODEL_NAME) == "comfyui"
    assert new_job_image_backend_id("juggernaut.safetensors") == "forge_webui"


def test_the_phone_pack_list_does_not_refuse_the_pack(tmp_path) -> None:
    fit = phone_fit(pack_of(tmp_path, ROWS))
    assert fit["mark"] != "cannot_run", fit


def test_the_pc_pack_validation_does_not_refuse_the_pack(tmp_path) -> None:
    pack = SimpleNamespace(
        name="lanterns",
        slots=[SimpleNamespace(index=0, text=ROWS[0]["text"], negative=NEGATIVE)],
        matrix=None,
        preset_data={},
    )
    projection = SimpleNamespace(
        policy=resolve_model_policy(KLEIN_COMFY_MODEL_NAME), model_name=KLEIN_COMFY_MODEL_NAME
    )
    frame = SimpleNamespace(_model_projection=projection, _target_resolver=lambda: None)
    readiness = PromptTabFrame._assess_pack_readiness(frame, pack, False)
    assert not readiness.refusals, readiness.refusals


@pytest.mark.parametrize(
    ("negative", "preset"),
    [
        ("x" * (NAG_MAX_TEXT_CHARS + 1), None),
        ("x" * 1000, {"txt2img": {"negative_prompt": "y" * 1000}}),
    ],
    ids=["row", "preset-and-row"],
)
def test_a_negative_too_long_for_comfy_is_said_before_queueing(tmp_path, negative, preset) -> None:
    rows = [{"text": "fine"}, {"text": "a paper lantern", "negative": negative}]
    if preset is not None:
        rows[0]["negative"] = ""
    fit = phone_fit(pack_of(tmp_path, rows, preset))
    assert fit["mark"] == "cannot_run"
    assert fit["reasons"][0].startswith("row 2: ") and str(NAG_MAX_TEXT_CHARS) in fit["reasons"][0]


def test_the_phone_pack_list_counts_the_global_words_for_the_limit(tmp_path) -> None:
    rows = [{"text": "a paper lantern", "negative": "x" * (NAG_MAX_TEXT_CHARS - 40)}]
    pack = pack_of(tmp_path, rows, {"txt2img": {"negative_prompt": ""}})
    assert phone_fit(pack)["mark"] != "cannot_run"
    fit = phone_fit(pack, global_negative="bad hands, extra fingers, watermark, text, logo")
    assert fit["mark"] == "cannot_run", fit
    assert fit["reasons"][0].startswith("row 1: ") and str(NAG_MAX_TEXT_CHARS) in fit["reasons"][0]


def saved_pack(env, folder) -> None:
    pack = pack_of(folder, ROWS, {"txt2img": SETTINGS})
    env.app.packs = [PromptPackInfo("lanterns", pack.info.path)]


def assert_queued_for_comfy(env, job_id: str) -> None:
    record = env.repository.get_job_model(job_id)._normalized_record
    assert record.backend_options["image"]["backend_id"] == "comfyui"
    assert record.negative_prompt.endswith(NEGATIVE), record.negative_prompt


def test_a_pack_job_from_the_pc_list_is_queued_for_comfy(native, tmp_path) -> None:  # noqa: F811
    saved_pack(native, tmp_path)
    native.app.on_pipeline_add_packs_to_job(["lanterns"])
    entries = native.app.app_state.job_draft.packs
    records = native.app.pipeline_controller._get_prompt_pack_builder().build_jobs(entries)
    (job_id,) = native.jobs.submit_njrs(records)
    assert_queued_for_comfy(native, job_id)


def test_a_pack_job_from_the_phone_is_queued_for_comfy(native, tmp_path) -> None:  # noqa: F811
    saved_pack(native, tmp_path)
    pack_id = native.call("packs")[1]["packs"][0]["id"]
    details = native.call("packs/" + pack_id)[1]
    status, preview = native.call(
        "preview",
        {
            "kind": "promptpack",
            "pack_id": pack_id,
            "revision": details["revision"],
            "slots": [0],
        },
    )
    assert status == 200, preview
    _, receipt = native.call("submit", {"preview_id": preview["preview_id"], "confirmed": True})
    assert receipt["state"] == "admitted", receipt
    assert_queued_for_comfy(native, receipt["job_ids"][0])


def sized(folder, width: int, height: int):
    return pack_of(folder, ROWS, {"txt2img": {**SETTINGS, "width": width, "height": height}})


@pytest.mark.parametrize("size", [(576, 1024), (768, 1280), (512, 512), (768, 1024)])
def test_the_sizes_of_the_owners_packs_run_as_they_are(tmp_path, size) -> None:
    fit = phone_fit(sized(tmp_path, *size))
    assert fit["mark"] != "cannot_run", fit
    assert "size_offer" not in fit


def test_a_size_outside_the_limits_is_refused_with_an_offer(tmp_path) -> None:
    fit = phone_fit(sized(tmp_path, 570, 1000))
    assert fit["mark"] == "cannot_run"
    assert fit["size_offer"] == {"asked": [570, 1000], "use": [576, 1008]}
    listed = {"id": "lanterns", "digest": "d" * 64, "fits": {"klein": fit}}
    validate_def(
        {"models": [{"id": "klein", "label": "Klein"}], "packs": [listed]}, "section_body_pack_fit"
    )


def test_the_size_chosen_on_the_pc_is_the_one_the_job_gets(native, tmp_path) -> None:  # noqa: F811
    pack = sized(tmp_path, 570, 1000)
    written = pack.info.path.read_bytes()
    native.app.packs = [PromptPackInfo("lanterns", pack.info.path)]
    native.app.app_state.pack_run_sizes["lanterns"] = PackRunSize(
        KLEIN_COMFY_MODEL_NAME, (570, 1000), (576, 1008)
    )
    native.app.on_pipeline_add_packs_to_job(["lanterns"])
    entries = native.app.app_state.job_draft.packs
    (record,) = native.app.pipeline_controller._get_prompt_pack_builder().build_jobs(entries)
    (stage,) = record.stage_chain
    assert (stage.width, stage.height) == (576, 1008)
    assert pack.info.path.read_bytes() == written  # the pack keeps its own size
