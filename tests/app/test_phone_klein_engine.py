"""KLEIN-EDIT-LEFT: a Klein edit on ComfyUI, with a second reference picture, from the PC and from the phone.

Fakes only: no ComfyUI, Forge, GPU or model. The page itself is ``tests/phone_e2e/test_prompt_edit.py``.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from src.app.phone_control import klein_engine, prompt_edit
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections import settings_section
from src.app.review_gateway_actions import AppActionCompiler
from src.app.site_phone_preview_host import PhonePreviewHost
from src.controller.klein_edit_job import prepare_klein_edit
from src.controller.review_batch_service import prepare_review_batch
from src.image_backends import comfy_klein_graphs
from src.image_backends.comfy_klein_edit import KLEIN_REFERENCES_KEY
from src.pipeline import klein_edit_reprocess
from src.pipeline.phone_settings_provenance import phone_settings_block
from src.review.klein_edit_engine import NOT_SET_UP, edit_request, job_lines
from src.review.workflow_adapter import ReviewWorkflowAdapter
from tests.app.test_phone_control_prompt_edit import (
    _app,
    _comparable,
    _compile,
    _digest,
    _hermetic_edits,  # noqa: F401 - an autouse fixture
    _source,
)
from tests.helpers.klein_comfy_files import install_klein_files
from tests.helpers.review_gateway_fakes import validate_def

WORDS = "make the coat blue"
SECOND_ID = "second-picture"


@pytest.fixture
def pictures(tmp_path, monkeypatch) -> tuple[Path, Path]:
    """The picture to edit and a second one, on a PC whose engine in Settings is Forge and whose ComfyUI has Klein."""

    monkeypatch.setattr(klein_edit_reprocess, "configured_image_backend_id", lambda: "forge_webui")
    install_klein_files(monkeypatch, tmp_path / "comfy")
    _source(monkeypatch)
    first, second = tmp_path / "first.png", tmp_path / "second.png"
    Image.new("RGB", (768, 1024), "#223344").save(first)
    Image.new("RGB", (1024, 1024), "#885522").save(second)
    return first, second


def _phone(tmp_path: Path, second: Path) -> AppActionCompiler:
    """The phone's compiler, with ``second`` published as ``SECOND_ID``."""

    digest = _digest(second)
    row = {"state": "published", "sha256": digest, "rel_path": second.name}
    ledger = SimpleNamespace(
        published=lambda name: row if name == SECOND_ID else None,
        file_digest=lambda _name, _sha: digest,
    )
    host = PhonePreviewHost(_app(), Mock(), tmp_path / "records.jsonl")
    context = ControlContext(host=host, repository=Mock(), output_root=tmp_path, ledger=ledger)
    return AppActionCompiler(host, repository=Mock(), output_root=tmp_path, context=context)


def _asked(second: Path | None = None) -> dict[str, str]:
    asked = {"mode": "klein_edit", "positive": WORDS, "engine": "comfyui"}
    if second is not None:
        asked |= {"second_library_id": SECOND_ID, "second_sha256": _digest(second)}
    return asked


def _hint(tmp_path: Path, first: Path, compiler: AppActionCompiler, **asked) -> str:
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, first, compiler, **asked)
    assert refused.value.detail == "setting_invalid"
    hint = refused.value.settings["hint"]
    assert len(hint) <= 200 and str(tmp_path) not in hint
    return hint


# -- the PC ----------------------------------------------------------------------------------------------------------


def test_a_klein_edit_with_comfyui_and_a_second_picture(pictures):
    first, second = pictures

    preview = prepare_klein_edit(_app(), first, WORDS, engine="comfyui", second=second)

    assert not preview.blocked
    [job] = preview.jobs
    assert job.backend_options["image"]["backend_id"] == "comfyui"
    [stage] = job.stage_chain
    assert [found["path"] for found in stage.extra[KLEIN_REFERENCES_KEY]] == [
        str(first),
        str(second),
    ]
    assert job_lines(job.extra_metadata) == [
        "Klein runs on ComfyUI with fixed settings: 4 steps, CFG 1.0.",
        "Pictures: first.png, then second.png.",
    ]


def test_comfyui_alone_and_forge_with_one_picture(pictures):
    first, _ = pictures

    [comfy] = prepare_klein_edit(_app(), first, WORDS, engine="comfyui").jobs
    [forge] = prepare_klein_edit(_app(), first, WORDS).jobs

    assert comfy.backend_options["image"]["backend_id"] == "comfyui"
    assert job_lines(comfy.extra_metadata)[1] == "Picture: first.png."
    assert forge.backend_options["image"]["backend_id"] == "forge_webui"
    assert job_lines(forge.extra_metadata) == [
        "Klein runs on Forge with fixed settings: 4 steps, CFG 1.0.",
        "Picture: first.png.",
    ]


def test_forge_with_a_second_picture_is_blocked_with_the_reason(pictures):
    first, second = pictures

    preview = prepare_klein_edit(_app(), first, WORDS, second=second)

    assert not preview.jobs
    assert "needs ComfyUI" in " ".join(str(item) for item in preview.blocked)


def test_the_request_that_names_nothing_is_the_one_of_before():
    assert edit_request() is True and edit_request("forge_webui") is True
    assert job_lines(None) == [] and job_lines({"reprocess": {"source_items": [{}]}}) == []


# -- the phone -------------------------------------------------------------------------------------------------------


def test_the_phone_makes_the_job_the_pc_makes(tmp_path, pictures):
    first, second = pictures
    app = _app()
    on_pc = prepare_review_batch(
        app,
        image_paths=[str(first)],
        stages=["img2img"],
        fallback_config=app.build_reprocess_config(["img2img"]),
        prompt_delta=WORDS,
        negative_prompt_delta="",
        prompt_mode="replace",
        negative_prompt_mode="replace",
        batch_size=1,
        source_metadata_by_image=ReviewWorkflowAdapter.with_klein_edit_request(
            {}, [first], edit_request("comfyui", second)
        ),
        group_by_model=False,
    )
    assert not on_pc.blocked

    compiled = _compile(tmp_path, first, _phone(tmp_path, second), **_asked(second))

    [job] = compiled.records
    assert _comparable(job) == _comparable(on_pc.jobs[0])
    assert compiled.lines[1:3] == (
        "Klein runs on ComfyUI with fixed settings: 4 steps, CFG 1.0.",
        "Pictures: this picture, then the second reference picture you chose.",
    )
    recorded = phone_settings_block(job.extra_metadata)["phone_settings"]
    assert recorded["engine"] == "comfyui" and recorded["second_library_id"] == SECOND_ID


def test_the_phone_edits_one_picture_with_comfyui(tmp_path, pictures):
    first, second = pictures

    compiled = _compile(tmp_path, first, _phone(tmp_path, second), **_asked())

    assert compiled.records[0].backend_options["image"]["backend_id"] == "comfyui"
    assert "Picture: this picture." in compiled.lines


def test_preview_tells_the_second_pictures_apart(tmp_path, pictures):
    first, second = pictures
    compiler = _phone(tmp_path, second)

    one = _compile(tmp_path, first, compiler, **_asked())
    two = _compile(tmp_path, first, compiler, **_asked(second))

    assert one.identity != two.identity


def test_naming_forge_changes_nothing(tmp_path, pictures):
    first, second = pictures
    compiler = _phone(tmp_path, second)
    plain = {"mode": "klein_edit", "positive": WORDS}

    named = _compile(tmp_path, first, compiler, **plain, engine="forge_webui")
    before = _compile(tmp_path, first, compiler, **plain)

    assert _comparable(named.records[0]) == _comparable(before.records[0])
    assert (named.lines, named.settings, named.identity) == (
        before.lines,
        before.settings,
        before.identity,
    )


def test_every_refusal_says_why(tmp_path, pictures, monkeypatch):
    first, second = pictures
    compiler = _phone(tmp_path, second)
    asked = _asked(second)

    assert _hint(tmp_path, first, compiler, **{**asked, "engine": "forge_webui"}) == (
        klein_engine.FORGE_TAKES_ONE
    )
    gone = {**asked, "second_library_id": "other"}
    assert _hint(tmp_path, first, compiler, **gone) == klein_engine.GONE
    Image.new("RGB", (1024, 1024), "#000001").save(second)
    assert _hint(tmp_path, first, compiler, **asked) == klein_engine.CHANGED
    Image.new("RGB", (1000, 1003)).save(second)
    odd = _hint(tmp_path, first, _phone(tmp_path, second), **_asked(second))
    assert "second reference picture" in odd and "1000x1003" in odd

    def nowhere():
        raise ValueError(f"no configuration in {tmp_path}")

    monkeypatch.setattr(comfy_klein_graphs, "comfy_model_folders", nowhere)
    assert _hint(tmp_path, first, compiler, **_asked()) == NOT_SET_UP


@pytest.mark.parametrize(
    "extra, detail",
    [
        ({"engine": "somewhere"}, "setting_invalid"),
        ({"steps": 30}, "setting_unknown"),
        ({"second_library_id": SECOND_ID}, "setting_invalid"),
    ],
)
def test_a_setting_that_does_not_fit_is_refused(tmp_path, pictures, extra, detail):
    first, second = pictures
    with pytest.raises(ActionRefused) as refused:
        _compile(tmp_path, first, _phone(tmp_path, second), **{**_asked(), **extra})
    assert refused.value.detail == detail


# -- the form, and an older gateway ----------------------------------------------------------------------------------


def _klein_form(tmp_path: Path) -> tuple[dict, dict]:
    host = PhonePreviewHost(_app(), Mock(), tmp_path / "records.jsonl")
    body = settings_section(
        ControlContext(host=host), lambda: ("Euler",), handlers=(prompt_edit.HANDLER,)
    ).body
    # The form uses only what every gateway's schema already takes, so an older one is sent the same form.
    validate_def(body, "section_body_settings")
    [form] = [found for found in body["sets"] if found["target"] == "prompt_edit_klein_edit"]
    return body, {entry["key"]: entry for entry in form["settings"]}


def test_the_form_offers_the_engines_in_the_pcs_order(tmp_path, pictures):
    body, form = _klein_form(tmp_path)

    engine = form["engine"]
    assert (engine["label"], engine["kind"], engine["default"]) == (
        "Made with",
        "choice",
        "forge_webui",
    )
    assert [choice["label"] for choice in engine["choices"]] == ["Forge", "ComfyUI"]
    others = [found for found in body["sets"] if found["target"] != "prompt_edit_klein_edit"]
    assert not [e for found in others for e in found["settings"] if e["key"] == "engine"]


def test_the_form_says_why_comfyui_cannot_be_chosen(tmp_path, pictures):
    for path in (tmp_path / "comfy").rglob("*"):
        if path.is_file():
            path.unlink()

    _, form = _klein_form(tmp_path)

    engine = form["engine"]
    assert (engine["kind"], engine["default"]) == ("fixed", "Forge")
    assert engine["help"].startswith("ComfyUI cannot be chosen: ComfyUI does not have these Klein")
    assert len(engine["help"]) <= 200
