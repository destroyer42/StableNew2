"""PHONE-CONTROL P4: for the same values, a phone clip is the job the desktop Video Workflow queues.

The desktop side is the real tab's own Queue (its widgets, pins and suggestions) over the real controller and NJR
builder; the phone side is the registered handler. Both compile from the real catalog. No Comfy, GPU or network.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clip_end, clips
from src.app.phone_control.plan import ControlContext
from src.app.review_gateway_protocol import ActionInput
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.wan_helper_loras import MAX_HELPER_SLOTS, WAN_HELPER_LORAS
from src.video.workflow_tasks import TASK_BETWEEN
from tests.app.test_v1_6_phone_continue import _setup
from tests.helpers.make_video_313 import make_app, make_image
from tests.helpers.video_tab_driver import drive

STANDARD_ID = "wan22_i2v_a14b_4step_full_picture_standard_v1"
SCENE = "a lighthouse keeper on the stairs"
#: What the phone's form sends for a new clip left as it starts: the default helper pair the desktop form shows.
DEFAULT_HELPERS = {
    f"helper_{number}{half}": item.default_strength if half else item.helper_id
    for number, item in enumerate(WAN_HELPER_LORAS[:MAX_HELPER_SLOTS], start=1)
    for half in ("", "_high", "_low")
}


def comparable(njr: Any) -> dict[str, Any]:
    """The job without what differs by construction: its id and time, the phone's own record of the changes and the
    surface that accepted a warning."""

    def clean(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                key: clean(item)
                for key, item in value.items()
                if key not in {"job_id", "created_ts", "created_at", "surface", "accepted_at"}
                and not str(key).startswith("phone_settings")
            }
        if isinstance(value, list | tuple):
            return [clean(item) for item in value]
        return value

    return clean(njr.to_dict())


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    # Whether this PC has RIFE decides the desktop's smoothing suggestion; both sides see "not found".
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


def _desktop(tk_root, tmp_path: Path, image: str, digest: str, *, helpers: bool = False):
    """``helpers``: keep the default helper pair a new clip starts with; the phone side then sends it too."""

    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    if not helpers:
        tab.helper_loras_panel.restore(None)
    tab.set_source_image_path(image, lineage={"source_artifact_id": f"sha256:{digest}"})
    tab.prompt_text.insert("1.0", SCENE)
    return tab, service


def _phone(root: Path, image: str, digest: str, settings: dict[str, Any]):
    context = ControlContext(
        app=SimpleNamespace(),
        host=SimpleNamespace(image_baseline=lambda _path: {"prompt": "unused"}),
        output_root=root,
    )
    options = ActionInput(settings=tuple(sorted({"prompt": SCENE, **settings}.items())))
    compiled = clips.HANDLER.compile_action(
        context, "make_video", Path(image), digest, (999,), options
    )
    [record] = compiled.records
    return record


CASES = {
    "the recommended engine, untouched but for a seed": ({"seed": 1234}, lambda tab: None),
    "a new clip with its default helpers": ({"seed": 5, **DEFAULT_HELPERS}, lambda tab: None),
    "a preset, as the preset sets it": (
        {"seed": 7, "preset": "gesture"},
        lambda tab: drive(tab).on_preset_chosen("Gesture"),
    ),
    "another engine, a typed length and motion words": (
        {
            "seed": 8,
            "workflow_id": STANDARD_ID,
            "duration_seconds": 2.0,
            "motion": "she waves at the camera",
        },
        lambda tab: (
            tab.workflow_var.set(STANDARD_ID),
            drive(tab).on_duration_entered("2.0"),
            tab.motion_intent_panel.phrase_var.set("she waves at the camera"),
        ),
    ),
    "a preset with its length changed": (
        {"seed": 9, "preset": "walk", "duration_seconds": 3.0},
        lambda tab: (drive(tab).on_preset_chosen("Walk"), drive(tab).on_duration_entered("3.0")),
    ),
}


@pytest.mark.gui
@pytest.mark.parametrize("case", list(CASES))
def test_a_phone_clip_is_the_desktop_video_workflow_job(tk_root, tmp_path, case) -> None:
    settings, edit = CASES[case]
    root = (tmp_path / "output").resolve()
    image = make_image(root / "run" / "portrait.png", size=(832, 1216))
    digest = hashlib.sha256(Path(image).read_bytes()).hexdigest()

    tab, service = _desktop(tk_root, tmp_path, image, digest, helpers="helper_1" in settings)
    edit(tab)
    tab.seed_var.set(str(settings["seed"]))
    drive(tab).submit()
    assert service.submitted, tab.status_var.get()
    desktop = service.submitted[-1]

    phone = _phone(root, image, digest, settings)

    assert comparable(phone) == comparable(desktop)


@pytest.mark.gui
@pytest.mark.parametrize("workflow_id", ["wan22_i2v_a14b_flf_v1", "ltx25_distilled_flf_v1"])
@pytest.mark.parametrize("prompt", [SCENE, ""])
def test_a_phone_clip_that_ends_on_a_picture_is_the_desktop_job(
    tk_root, tmp_path, monkeypatch, workflow_id, prompt
) -> None:
    root = (tmp_path / "output").resolve()
    image = make_image(root / "run" / "portrait.png", size=(832, 1216))
    end = make_image(root / "run" / "end.png", size=(832, 1216))
    digest, end_digest = (
        hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in (image, end)
    )

    tab, service = _desktop(tk_root, tmp_path, image, digest)
    assert tab.select_task(TASK_BETWEEN)
    if tab.workflow_var.get() != workflow_id:
        tab.workflow_var.set(workflow_id)
    tab.set_source_image_path(image, lineage={"source_artifact_id": f"sha256:{digest}"})
    tab.end_anchor_var.set(end)
    tab.prompt_text.delete("1.0", "end")
    tab.prompt_text.insert("1.0", prompt)
    tab.seed_var.set("21")
    drive(tab).submit()
    assert service.submitted, tab.status_var.get()

    monkeypatch.setattr(clip_end, "resolve_item", lambda *_args: (Path(end), end_digest))
    context = ControlContext(
        app=SimpleNamespace(),
        host=SimpleNamespace(image_baseline=lambda _path: {"prompt": "unused"}),
        output_root=root,
        ledger=object(),
    )
    asked = {
        "seed": 21,
        "workflow_id": workflow_id,
        "end_library_id": "a" * 32,
        "end_sha256": end_digest,
        **({"prompt": prompt} if prompt else {}),
    }
    compiled = clips.HANDLER.compile_action(
        context,
        "make_video",
        Path(image),
        digest,
        (999,),
        ActionInput(settings=tuple(sorted(asked.items()))),
    )
    [record] = compiled.records

    assert record.config["video_workflow"]["end_anchor_path"]
    assert comparable(record) == comparable(service.submitted[-1])


@pytest.mark.gui
def test_a_continued_clip_that_ends_on_a_picture_is_the_desktop_job(
    tk_root, tmp_path, monkeypatch
) -> None:
    """The PC's "End on a picture..." on a continued clip, from the frame the phone's continuation chose."""

    root = (tmp_path / "output").resolve()
    env = _setup(root)
    end = make_image(root / "run" / "end.png", size=(832, 1216))
    end_digest = hashlib.sha256(Path(end).read_bytes()).hexdigest()
    monkeypatch.setattr(clip_end, "resolve_item", lambda *_args: (Path(end), end_digest))
    monkeypatch.setattr(clips, "phone_storyboard_service", lambda *_args: env.service)
    workflow_id = "wan22_i2v_a14b_flf_v1"
    asked = {
        "workflow_id": workflow_id,
        "end_library_id": "a" * 32,
        "end_sha256": end_digest,
        "duration_seconds": 3.0,
        "prompt": SCENE,
        "motion": "",
        "negative": "",
    }
    context = ControlContext(
        app=SimpleNamespace(job_service=None), output_root=root, ledger=object()
    )
    compiled = clips.HANDLER.compile_action(
        context,
        "continue_clip",
        env.clip,
        env.digest,
        (21,),
        ActionInput(settings=tuple(sorted(asked.items()))),
    )
    [phone] = compiled.records
    metadata = phone.to_dict()["provenance"]["metadata"]
    frame = metadata["video_workflow"]["source_identity"]["original_path"]

    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    tab.helper_loras_panel.restore(None)  # the continued clip ran none
    tab.source_image_var.set(frame)
    drive(tab).continue_to_picture()
    # The one difference kept: the phone also records the frame's digest as the clip's parent, which the PC leaves out.
    lineage = {"source_artifact_id": metadata["parent_artifact_id"]}
    tab.set_source_image_path(frame, lineage=lineage)
    assert tab.workflow_var.get() == workflow_id
    tab.end_anchor_var.set(end)
    tab.prompt_text.insert("1.0", SCENE)
    drive(tab).on_duration_entered("3.0")
    tab.negative_prompt_text.delete("1.0", "end")
    tab.negative_prompt_text.insert("1.0", "blurry, watermark")  # the continued clip's own
    tab.seed_var.set("21")
    drive(tab).pins.pinned.discard(
        "seed"
    )  # a continuation always draws a new seed; here both drew 21
    drive(tab).submit()
    assert service.submitted, tab.status_var.get()

    assert comparable(phone) == comparable(service.submitted[-1])
