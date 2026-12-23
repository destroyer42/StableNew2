"""PHONE-PICTURE-TOOLS on the PC: ``use_picture`` from a picture to a job that carries the right unit and map.

Hermetic: temporary images, tiny weight files, the real map service around stand-in detectors, and the real ControlNet
compiler. No backend, queue or GPU.
"""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from src.app.phone_control import registry, use_picture
from src.app.phone_control.plan import ActionRefused, ControlContext, StillWorking
from src.app.review_gateway_actions import (
    ActionInput,
    AppActionCompiler,
    GatewayActions,
    model_choice_id,
)
from src.app.review_gateway_protocol import acknowledgement, parse_record
from src.app.review_gateway_store import SyncLedger
from src.assets import AssetKind
from src.conditioning import openpose_snapshot
from src.conditioning.reference_map import providers
from src.conditioning.reference_map.contracts import MethodIdentity, ReferenceMapError
from src.pipeline import openpose_compile
from tests.app.test_review_gateway_rework_settings import _raw, _schema_check
from tests.conditioning.openpose_fixtures_210 import write_controlnet_weights
from tests.conditioning.reference_map_fixtures_230 import pure_service

MODEL = "juggernautXL_v9.safetensors"
OTHER = "sdxl_base_1.0.safetensors"
KLEIN = "flux-2-klein-4b-fp8.safetensors"
WORDS = "a lighthouse at dusk, <lora:sea:0.6>"
WEIGHTS = {
    "pose": "xinsir_openpose_sdxl",
    "outlines": "diffusers_xl_canny_full",
    "depth": "diffusers_xl_depth_full",
}


class Stub(providers.CannyProvider):
    """A detector that inverts the picture, or fails with ``code``."""

    def __init__(self, code: str = "") -> None:
        self.code = code
        self.calls = 0

    def availability(self) -> tuple[str, ...]:
        return ()

    def produce(self, source: Any, context: Any) -> Any:
        self.calls += 1
        if self.code:
            raise ReferenceMapError(self.code, "C:/private/file.png failed")
        return providers.Produced(255 - source.rgb, MethodIdentity("stub", 1, {}), runtime={})


class Desk:
    """The handler over a temporary models folder and a host with three checkpoints."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folder = tmp_path / "webui" / "models" / "ControlNet"
        self.folder.mkdir(parents=True)
        for name in WEIGHTS.values():
            write_controlnet_weights(self.folder / f"{name}.safetensors")
        self.stubs = {"openpose": Stub(), "depth": Stub()}
        assets = SimpleNamespace(
            webui_root=tmp_path / "webui",
            supported_roots=lambda: ((AssetKind.CONTROLNET, self.folder),),
        )
        monkeypatch.setattr(use_picture, "_registry", lambda: assets)
        monkeypatch.setattr(
            use_picture, "_map_service", lambda: pure_service(assets, providers=self.stubs)
        )
        from src.conditioning import identity_unit

        face = SimpleNamespace(key=identity_unit.DEFAULT_MODEL, available=True)
        self.faces = [face]
        monkeypatch.setattr(identity_unit, "face_model_choices", lambda *_args: tuple(self.faces))
        for module in (openpose_compile, openpose_snapshot):
            monkeypatch.setattr(module, "default_snapshot_root", lambda: tmp_path / "frozen")
        self.models = [OTHER, MODEL, KLEIN]
        self.baseline: dict[str, Any] = {
            "prompt": WORDS,
            "negative_prompt": "blurry",
            "model": MODEL,
            "config": {"steps": 34, "cfg_scale": 5.5, "sampler_name": "Euler a"},
        }
        host = SimpleNamespace(
            gateway_models=lambda: tuple(self.models),
            image_baseline=lambda _path: dict(self.baseline),
        )
        self.context = ControlContext(host=host)
        self.handler = use_picture.UsePictureHandler()
        self.image = tmp_path / "source.png"
        drawn = Image.new("RGB", (400, 600), "#223344")
        ImageDraw.Draw(drawn).rectangle((100, 100, 300, 500), fill="#ddeeff")
        drawn.save(self.image)
        self.digest = hashlib.sha256(self.image.read_bytes()).hexdigest()

    def compile(self, **settings: Any) -> Any:
        options = ActionInput(settings=tuple(settings.items()))
        for _ in range(400):
            try:
                return self.handler.compile_action(
                    self.context, "use_picture", self.image, self.digest, (99,), options
                )
            except StillWorking:
                time.sleep(0.02)
        raise AssertionError("the map was never made")

    def refused(self, **settings: Any) -> ActionRefused:
        with pytest.raises(ActionRefused) as refused:
            self.compile(**settings)
        return refused.value


@pytest.fixture
def desk(tmp_path, monkeypatch):
    return Desk(tmp_path, monkeypatch)


def _unit(job: Any) -> dict[str, Any]:
    (unit,) = job.config["controlnet_units"]["units"]
    return unit


@pytest.mark.parametrize("tool", ["pose", "outlines", "depth"])
def test_the_job_carries_the_unit_and_the_map_made_from_the_picture(desk, tool):
    compiled = desk.compile(tool=tool, positive="a knight", strength=0.8, start=0.1, end=0.7)

    (job,) = compiled.records
    unit = _unit(job)
    assert (unit["modality"], unit["model"]) == (use_picture.TOOLS[tool][1], WEIGHTS[tool])
    assert (unit["weight"], unit["guidance_start"], unit["guidance_end"]) == (0.8, 0.1, 0.7)
    frozen = Path(unit["snapshot"]["path"])
    with Image.open(frozen) as made:
        assert made.size == (400, 600)
    assert frozen.read_bytes() != desk.image.read_bytes()
    assert job.positive_prompt == "a knight"
    assert "controlnet_units" in job.provenance.metadata["conditioning"]
    assert job.provenance.metadata["use_picture"]["source_sha256"] == desk.digest


def test_the_same_face_uses_the_picture_itself(desk):
    (job,) = desk.compile(tool="face", positive="a knight").records

    unit = _unit(job)
    assert unit["modality"] == "identity"
    assert Path(unit["snapshot"]["path"]).read_bytes() == desk.image.read_bytes()


def test_the_form_comes_first_and_makes_no_map(desk):
    refused = desk.refused(tool="pose")

    assert refused.detail == "prompt_required"
    form = {item["key"]: item for item in refused.settings["settings"]}
    assert "lighthouse" in form["positive"]["value"]
    assert form["checkpoint"]["default"] == model_choice_id(MODEL)
    assert [item["id"] for item in form["checkpoint"]["choices"]] == [
        model_choice_id(OTHER),
        model_choice_id(MODEL),
    ]
    assert (form["steps"]["default"], form["cfg"]["default"]) == (34, 5.5)
    assert desk.stubs["openpose"].calls == 0
    _schema_check("action_settings", {k: v for k, v in refused.settings.items() if k != "target"})


def test_the_pictures_own_words_and_settings_are_kept(desk):
    form = {i["key"]: i for i in desk.refused(tool="pose").settings["settings"]}
    (job,) = desk.compile(tool="pose", positive=form["positive"]["value"]).records

    assert job.positive_prompt == WORDS and job.negative_prompt == "blurry"
    assert (job.base_model, job.steps, job.cfg_scale) == (MODEL, 34, 5.5)
    assert job.sampler_name == "Euler a"
    assert (job.width, job.height) == (832, 1280)


def test_another_checkpoint_starts_from_the_usual_numbers(desk):
    (job,) = desk.compile(
        tool="pose", positive="a knight", checkpoint=model_choice_id(OTHER)
    ).records

    assert job.base_model == OTHER
    assert (job.steps, job.scheduler) == (28, "Karras")


def test_the_map_is_made_once_and_the_revision_is_the_same_on_confirm(desk):
    first = desk.compile(tool="depth", positive="a knight")
    second = desk.compile(tool="depth", positive="a knight")

    assert first.identity == second.identity
    assert first.identity != desk.compile(tool="depth", positive="a knight", strength=0.3).identity
    assert desk.stubs["depth"].calls == 1


def test_a_picture_changed_before_the_queue_is_refused(desk):
    compiled = desk.compile(tool="outlines", positive="a knight")
    compiled.require_current()
    desk.image.write_bytes(b"other")

    with pytest.raises(ActionRefused, match="source_changed"):
        compiled.require_current()


def test_a_picture_without_a_person_says_so_in_plain_words(desk):
    desk.stubs["openpose"].code = "no_people"

    refused = desk.refused(tool="pose", positive="a knight")

    assert refused.detail == "operation_unsupported"
    assert refused.result["why"].startswith("The PC found no person")
    _schema_check("control_result_use_picture", refused.result)


def test_an_unknown_failure_shows_no_path(desk):
    desk.stubs["openpose"].code = "inference_failed"

    assert "private" not in desk.refused(tool="pose", positive="a knight").result["why"]


@pytest.mark.parametrize(
    ("settings", "detail"),
    [
        ({"tool": "mask", "positive": "x"}, "setting_invalid"),
        ({"tool": "pose", "positive": "  "}, "prompt_required"),
        ({"tool": "pose", "positive": "x", "start": 0.8, "end": 0.2}, "setting_invalid"),
        ({"tool": "pose", "positive": "x", "colour": 1}, "setting_unknown"),
        ({"tool": "pose", "positive": "x", "checkpoint": "0" * 16}, "setting_invalid"),
    ],
)
def test_a_bad_request_is_refused(desk, settings, detail):
    assert desk.refused(**settings).detail == detail


def test_no_checkpoint_that_fits_is_refused(desk):
    desk.models = [KLEIN]

    assert desk.refused(tool="pose", positive="x").detail == "model_unavailable"


def test_the_section_says_what_this_pc_can_do(desk):
    (desk.folder / f"{WEIGHTS['depth']}.safetensors").unlink()
    desk.faces.clear()

    source, _part = desk.handler.section_sources(desk.context)
    ((section,),) = (source.build(),)

    assert (source.feature, section.name) == ("use_picture", "use_picture")
    tools = {tool["id"]: tool for tool in section.body["tools"]}
    assert [name for name, tool in tools.items() if tool["available"]] == ["pose", "outlines"]
    assert "depth ControlNet model" in tools["depth"]["why"] and "face" in tools["face"]["why"]
    assert [model["label"] for model in section.body["models"]] == [OTHER, MODEL]
    _schema_check("section_body_use_picture", section.body)
    assert desk.refused(tool="depth", positive="x").detail == "operation_unsupported"


def test_prepare_then_queue_through_the_gateways_own_steps(desk, tmp_path, monkeypatch):
    monkeypatch.setattr(use_picture.HANDLER, "_maps", OrderedDict())
    compiler = AppActionCompiler(desk.context.host, repository=Mock(), output_root=tmp_path)
    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    admitted: list[Any] = []

    def admit(_owner: str, _receipt: str, compiled: Any, *_rest: Any) -> list[str]:
        admitted.extend(compiled.records)
        return [record.job_id for record in compiled.records]

    actions = GatewayActions(ledger, compiler, admit, owner_of=lambda device: device)

    def send(**params: Any) -> tuple[str, Any]:
        raw = _raw(params, "use_picture")
        raw["target"] = {"library_id": "a" * 32, "sha256": desk.digest}
        record = parse_record(raw)
        outcome = actions.handle(record, desk.image)
        for _ in range(400):
            if (
                outcome.outcome != "in_progress"
            ):  # the map is still being made: the sync loop asks again
                break
            time.sleep(0.02)
            outcome = actions.handle(record, desk.image)
        answer = acknowledgement(
            record.record_id, outcome.outcome, reason_code=outcome.reason, receipt=outcome.receipt
        )
        _schema_check("acknowledgement", answer)
        return record.record_id, outcome

    try:
        _, form = send(step="prepare", settings={"tool": "pose"})
        assert form.receipt["detail"] == "prompt_required" and form.receipt["settings"]
        wanted = {"tool": "pose", "positive": "a knight", "strength": 0.6}
        prepared, shown = send(step="prepare", settings=wanted, settings_version=1)
        revision = shown.receipt["action_summary"]["revision"]
        assert not admitted
        _, queued = send(step="confirm", prepared_record=prepared, summary_revision=revision)
        assert queued.outcome == "applied"
    finally:
        ledger.close()
    (job,) = admitted
    assert (_unit(job)["modality"], _unit(job)["weight"]) == ("openpose", 0.6)
    assert desk.stubs["openpose"].calls == 1


def test_the_action_is_registered():
    assert registry.ACTIONS["use_picture"] is use_picture.HANDLER


@pytest.mark.parametrize(
    ("size", "expected"),
    [((1000, 1000), (1024, 1024)), ((3000, 1000), (1472, 704)), ((832, 1216), (832, 1216))],
)
def test_the_new_size_keeps_the_shape(size, expected):
    assert use_picture.new_size(*size) == expected
