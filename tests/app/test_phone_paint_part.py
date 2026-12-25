"""PHONE-PICTURE-TOOLS slice 2 on the PC: a painted part to the job Review's own mask editor makes from the same mask.

Hermetic: temporary pictures, the real preview host and masked-edit compiler. No backend, queue or GPU.
"""

from __future__ import annotations

import hashlib
import io
import json
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image, ImageOps

from src.app.phone_control import paint_part, use_picture
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.review_gateway_actions import (
    ActionInput,
    AppActionCompiler,
    GatewayActions,
    model_choice_id,
)
from src.app.review_gateway_protocol import ProtocolError, acknowledgement, parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.site_phone_preview_host import PhonePreviewHost
from src.controller.masked_edit_service import MaskEditSettings, prepare_mask_edit
from src.controller.review_batch_service import review_output_dir
from src.pipeline.drawn_strokes import draw_mask
from src.pipeline.image_edit_inputs import KEY, read_source
from tests.app import test_review_gateway_rework_settings as rework
from tests.app.test_review_gateway_rework_settings import (
    NESTED,
    _app,
    _hermetic_edits,  # noqa: F401 - the autouse fixture: its own snapshot folder and model families
    _raw,
    _schema_check,
)

ACTION = "use_picture"
#: Near the top left of the picture as it is seen.
DRAWING = {
    "v": 1,
    "strokes": [{"tool": "brush", "size": 0.2, "points": [[0.2, 0.15], [0.45, 0.15]]}],
}
SIZE = (120, 200)


class Desk:
    def __init__(self, tmp_path: Path, baseline: Any = NESTED) -> None:
        self.app = _app(baseline)
        self.host = PhonePreviewHost(self.app, Mock(), tmp_path / "records.jsonl")
        self.context = ControlContext(self.app, self.host)
        self.image = tmp_path / "source.png"
        Image.new("RGB", SIZE, "#223344").save(self.image)
        self.root = tmp_path

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.image.read_bytes()).hexdigest()

    def compile(self, drawing: Any = DRAWING, **settings: Any) -> Any:
        options = ActionInput(settings=tuple({"tool": "part", **settings}.items()), drawing=drawing)
        return use_picture.UsePictureHandler().compile_action(
            self.context, ACTION, self.image, self.digest, (9,), options
        )

    def refused(self, *args: Any, **settings: Any) -> ActionRefused:
        with pytest.raises(ActionRefused) as refused:
            self.compile(*args, **settings)
        return refused.value


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


def _mask(job: Any) -> np.ndarray:
    with Image.open(job.config["img2img"][KEY]["mask"]["path"]) as mask:
        return np.asarray(mask)


def _plain(job: Any) -> dict[str, Any]:
    """A job without its own ids and times, and without what the phone notes beside it."""

    found = json.loads(json.dumps(asdict(job), default=str))
    for key in ("job_id", "created_ts", "provenance", "extra_metadata"):
        found.pop(key, None)
    return found


def test_the_job_is_the_one_the_pcs_own_mask_editor_makes(desk):
    compiled = desk.compile(positive="a red boat", denoise=0.6, mask_blur=8, padding=64)
    ours = compiled.records[0]

    theirs = prepare_mask_edit(
        source_path=str(desk.image),
        source_sha256=desk.digest,
        mask_data=draw_mask(DRAWING, SIZE),
        settings=MaskEditSettings("a red boat", 0.6, 8, 64),
        fallback_config=deepcopy(desk.app.build_reprocess_config(["img2img"])),
        baseline=desk.host.image_baseline(desk.image),
        output_dir=review_output_dir(desk.app),
    ).job

    assert _plain(ours) == _plain(theirs)
    noted = set(theirs.extra_metadata or {})
    assert {key: ours.extra_metadata[key] for key in noted} == theirs.extra_metadata
    assert ours.source.parent_artifact_id == f"sha256:{desk.digest}"
    assert (compiled.reprocess, compiled.pairs_original) == (True, True)


def test_keeping_the_painted_part_is_the_job_the_pcs_own_tick_makes(desk):
    compiled = desk.compile(positive="a red boat", keep_painted=True)
    painted = desk.compile(positive="a red boat")

    with Image.open(io.BytesIO(draw_mask(DRAWING, SIZE))) as mask:  # as mask_editor_dialog.py does
        stream = io.BytesIO()
        ImageOps.invert(mask).save(stream, format="PNG")
    theirs = prepare_mask_edit(
        source_path=str(desk.image),
        source_sha256=desk.digest,
        mask_data=stream.getvalue(),
        settings=MaskEditSettings("a red boat"),
        fallback_config=deepcopy(desk.app.build_reprocess_config(["img2img"])),
        baseline=desk.host.image_baseline(desk.image),
        output_dir=review_output_dir(desk.app),
    ).job

    assert _plain(compiled.records[0]) == _plain(theirs)
    assert (_mask(compiled.records[0]) == 255 - _mask(painted.records[0])).all()
    assert compiled.identity != painted.identity
    assert compiled.lines[0] != painted.lines[0]
    assert compiled.settings["keep_painted"] is True


def test_not_keeping_the_painted_part_is_the_job_of_a_page_without_the_setting(desk):
    older = desk.compile(positive="a red boat")
    off = desk.compile(positive="a red boat", keep_painted=False)

    assert _plain(off.records[0]) == _plain(older.records[0])
    assert (off.settings, off.identity) == (older.settings, older.identity)
    assert "keep_painted" not in older.settings


def test_the_form_has_the_pc_editors_numbers_and_needs_no_drawing(desk):
    form = desk.refused(None)

    assert form.detail == "prompt_required"
    settings = {item["key"]: item for item in form.settings["settings"]}
    usual = MaskEditSettings("")
    assert [settings[key]["default"] for key in ("denoise", "mask_blur", "padding")] == [
        usual.denoise,
        usual.mask_blur,
        usual.padding,
    ]
    assert settings["checkpoint"]["default"] == model_choice_id("sdxl")
    assert "value" not in settings["positive"]
    untouched = desk.compile(positive="a boat").records[0].config["img2img"]
    assert untouched["denoising_strength"] == usual.denoise


def test_another_checkpoint_leaves_the_recorded_settings_out(desk):
    other = model_choice_id("other_sdxl")

    job = desk.compile(positive="a boat", checkpoint=other).records[0]

    assert job.base_model == "other_sdxl"
    assert "adetailer_hands_steps" not in json.dumps(job.config)


def _camera_colours() -> Image.Image:
    """The picture as it is seen: 120 by 200, red where ``DRAWING`` paints, blue elsewhere."""

    seen = Image.new("RGB", SIZE, "#0000ff")
    painted = Image.open(io.BytesIO(draw_mask(DRAWING, SIZE)))
    seen.paste("#ff0000", (0, 0), painted)
    return seen


@pytest.mark.parametrize(
    ("orientation", "stored"),
    [
        (3, Image.Transpose.ROTATE_180),
        (6, Image.Transpose.ROTATE_90),
        (8, Image.Transpose.ROTATE_270),
    ],
)
def test_a_turned_photo_is_changed_where_it_was_painted(desk, orientation, stored):
    exif = Image.Exif()
    exif[0x0112] = orientation
    _camera_colours().transpose(stored).save(desk.image, exif=exif)

    compiled = desk.compile(positive="a boat")
    job = compiled.records[0]

    source = read_source(job.input_image_paths[0])
    with Image.open(io.BytesIO(source.data)) as seen:
        assert seen.getexif().get(0x0112, 1) == 1
        red = np.asarray(seen.convert("RGB"))[:, :, 0] > 128
    assert np.array_equal(red, _mask(job) > 0)
    stage = job.config["img2img"]
    assert (stage["width"], stage["height"]) == SIZE
    assert job.source.parent_artifact_id == f"sha256:{desk.digest}"
    Image.new("RGB", SIZE).save(desk.image)
    with pytest.raises(Exception, match="source_changed"):
        compiled.require_current()


def test_refusals_say_why(desk, monkeypatch):
    erased = {"v": 1, "strokes": [{**DRAWING["strokes"][0], "tool": "erase"}]}

    assert "Paint over" in desk.refused(None, positive="x").result["why"]
    assert "Paint over" in desk.refused(erased, positive="x").result["why"]
    assert desk.refused(positive="x", mask_blur="wide").detail == "setting_invalid"
    assert desk.refused(positive="  ").detail == "prompt_required"
    Image.new("RGB", (5000, 80)).save(desk.image)
    assert desk.refused(positive="x").detail == "operation_unsupported"
    monkeypatch.setattr(rework, "MODELS", [])
    desk.app.app_state.resources["models"] = []
    assert desk.refused(positive="x").detail == "model_unavailable"


def test_only_this_tool_takes_a_drawing(desk):
    options = ActionInput(settings=(("tool", "face"), ("positive", "x")), drawing=DRAWING)
    with pytest.raises(ActionRefused, match="setting_invalid"):
        use_picture.HANDLER.compile_action(
            desk.context, ACTION, desk.image, desk.digest, (9,), options
        )
    for action, params in (
        ("fix_face", {"step": "prepare", "drawing": DRAWING}),
        (ACTION, {"step": "prepare", "drawing": {"v": 1, "strokes": []}}),
    ):
        with pytest.raises(ProtocolError):
            parse_record(_raw(params, action))


def test_the_section_says_whether_this_pc_can(desk):
    sources = use_picture.HANDLER.section_sources(desk.context)
    (source,) = [item for item in sources if item.feature == paint_part.FEATURE]

    (section,) = source.build()
    desk.app.app_state.resources["models"] = []
    (without,) = source.build()

    assert section.name == "paint_part" and section.body["available"]
    assert [model["label"] for model in section.body["models"]] == ["other_sdxl", "sdxl"]
    assert (without.body["available"], bool(without.body["why"])) == (False, True)
    for body in (section.body, without.body):
        _schema_check("section_body_paint_part", body)


@pytest.mark.parametrize("away", [False, True])
def test_through_the_gateways_own_steps(desk, away):
    compiler = AppActionCompiler(desk.host, repository=Mock(), output_root=desk.root)
    ledger = SyncLedger(desk.root / "ledger.sqlite3")
    admitted: list[Any] = []

    def admit(_owner: str, _receipt: str, compiled: Any, *_rest: Any) -> list[str]:
        compiled.require_current()
        admitted.extend(compiled.records)
        return [record.job_id for record in compiled.records]

    actions = GatewayActions(ledger, compiler, admit, owner_of=lambda device: device)

    def send(**params: Any) -> tuple[str, Any]:
        raw = _raw(params, ACTION)
        raw["target"] = {"library_id": "a" * 32, "sha256": desk.digest}
        _schema_check("outbox_record", raw)
        record = parse_record(raw)
        outcome = actions.handle(record, desk.image)
        answer = acknowledgement(
            record.record_id, outcome.outcome, reason_code=outcome.reason, receipt=outcome.receipt
        )
        _schema_check("acknowledgement", answer)
        return record.record_id, outcome

    wanted = {"settings": {"tool": "part", "positive": "a boat"}, "drawing": DRAWING}
    try:
        if away:
            _, queued = send(step="queue", **wanted)
        else:
            prepared, shown = send(step="prepare", **wanted)
            revision = shown.receipt["action_summary"]["revision"]
            elsewhere = {"v": 1, "strokes": [{**DRAWING["strokes"][0], "size": 0.1}]}
            _, other = send(step="prepare", **{**wanted, "drawing": elsewhere})
            assert other.receipt["action_summary"]["revision"] != revision
            assert not admitted
            _, queued = send(step="confirm", prepared_record=prepared, summary_revision=revision)
    finally:
        ledger.close()
    assert queued.outcome == "applied"
    (job,) = admitted
    with Image.open(io.BytesIO(draw_mask(DRAWING, SIZE))) as expected:
        assert np.array_equal(_mask(job), np.asarray(expected))
