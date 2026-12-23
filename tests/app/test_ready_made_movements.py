"""REFPACK-MOTION-LIB: a ready-made movement and a character's start picture as an ordinary Animate-2 job.

The real controller, Motion Library, FFmpeg and compile, with the environment of ``test_phone_follow``. "The PC" is the
library picker's own session and ports (no Tk) followed by the tab's steps; the phone is its composed action path.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control.characters import character_starts_section
from src.controller import video_workflow_controller as workflow_controller
from src.generation_profiles.characters import CharacterShelf, start_picture
from src.generation_profiles.store import GenerationProfileStore
from src.gui.view_contracts.motion_library_contract import (
    MotionLibrarySession,
    motion_library_ports,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.video.follow_clip import follow_engine, source_orientation
from src.video.motion_library import ready_made
from src.video.motion_library.derivation import derivation_lines
from src.video.motion_library.models import LOCATOR_MANAGED
from src.video.motion_library.search import SearchQuery
from src.video.skeleton_driver_clips import BASE_SIZE, FRAMES, MOVEMENTS, movement_keypoints
from tests.app import test_phone_follow as follow_tests
from tests.app.test_phone_follow import ANIMATE2, Env, meta, needs_ffmpeg, stage
from tests.helpers.review_gateway_fakes import validate_def

_declared_host = follow_tests._declared_host
isolated = follow_tests.isolated
env = follow_tests.env
WAVE = "ready_wave"


class ManualRunner(BackgroundWorkRunner):
    """The picker's background work, run by the test after the click, on this thread."""

    def __init__(self) -> None:
        self.queue: list[Any] = []
        super().__init__(
            spawn=lambda _name, target: self.queue.append(target), dispatch=lambda fn: fn()
        )

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


def _drawn(env: Env) -> list[Any]:
    return [
        asset
        for asset in env.controller.motion_library().assets()
        if asset.derivation is not None and asset.derivation.source_type == ready_made.SOURCE_TYPE
    ]


def _pick_on_pc(env: Env, movement: str, workflow: tuple[str, str], seconds: float | None) -> Any:
    """The picker: refresh, choose the movement by its row, Use as driving clip. The background work runs at once."""

    plans: list[Any] = []
    runner = ManualRunner()
    session = MotionLibrarySession(
        ports=motion_library_ports(lambda: env.controller, lambda: (str(env.image), seconds)),
        runner=runner,
        selected_workflow=lambda: workflow,
        on_change=lambda: None,
        on_handoff=plans.append,
    )
    session.refresh()
    runner.run_all()
    assert movement in [row.asset_id for row in session.view().rows]
    session.select(movement)
    session.use_as_driving()
    runner.run_all()
    return plans[0] if plans else session.view()


# -- one driver for the PC and the phone -------------------------------------------------------------------------------


@needs_ffmpeg
@pytest.mark.parametrize("align", ["fit", "none"])
def test_the_pc_and_the_phone_queue_the_same_driver(env: Env, align: str) -> None:
    engine = follow_engine(env.controller)
    plan = _pick_on_pc(env, WAVE, (engine.workflow_id, engine.workflow_version), None)
    assert plan.ok, plan.refusal
    (drawn,) = _drawn(env)
    assert plan.sha256 == drawn.sha256 and plan.asset_id == drawn.asset_id

    env.asset = WAVE
    summary, answer = env.queue(
        **env.settings(align=align, seed=11, motion_sha256=ready_made.definition_digest(WAVE))
    )

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((phone,),) = env.submitted
    assert len(_drawn(env)) == 1, "the phone used the clip the PC's choice had drawn"
    assert meta(phone)["motion_library_asset"]["asset_id"] == drawn.asset_id
    assert meta(phone)["motion_library_asset"]["sha256"] == plan.sha256

    env.asset = plan.asset_id
    frames, record = follow_tests._tab_preparation(env, align)
    config = stage(phone)
    assert config["workflow_id"] == ANIMATE2
    assert config["frame_count"] == frames.frames
    assert config["pose_video_sha256"] == record["derived"]["sha256"]
    assert config["motion_source_preparation"].get("alignment") == record.get("alignment")
    assert ("alignment" in config["motion_source_preparation"]) is (align == "fit")


@needs_ffmpeg
def test_the_drawn_clip_has_the_jobs_size_and_length_and_says_where_it_is_from(env: Env) -> None:
    engine = follow_engine(env.controller)
    identity = (engine.workflow_id, engine.workflow_version)
    _pick_on_pc(env, WAVE, identity, None)
    _pick_on_pc(env, WAVE, identity, None)
    _pick_on_pc(env, WAVE, identity, 2.0)

    long, short = sorted(_drawn(env), key=lambda asset: -asset.frame_count)
    size, frames = ready_made.drawing_for_job(engine.record, source_orientation(env.image), None)
    assert (long.width, long.height) == size and long.frame_count == frames == FRAMES
    assert short.frame_count < long.frame_count and (short.width, short.height) == size
    assert long.locator.mode == LOCATOR_MANAGED
    assert long.derivation.source_name == WAVE
    assert long.derivation.source_sha256 == ready_made.definition_digest(WAVE)
    text = "\n".join(derivation_lines(long.derivation, source_present=None))
    assert "drawn by the app" in text and "animation file" not in text


@needs_ffmpeg
def test_a_drawn_clip_whose_file_is_gone_is_drawn_again(env: Env) -> None:
    store = env.controller.motion_library()
    first = ready_made.ensure_clip(store, WAVE, (256, 256), 21)
    store.asset_path(first).unlink()

    again = ready_made.ensure_clip(store, WAVE, (256, 256), 21)

    assert store.asset_path(again).is_file()


@needs_ffmpeg
def test_the_line_up_uses_the_drawings_own_figure(env: Env, monkeypatch) -> None:
    """Only the start picture is analysed; no detector is asked to find a person in a drawing."""

    seen: list[int] = []

    def detect(images: Any, cancel: Any) -> Any:
        seen.append(len(images))
        return follow_tests._found(images, cancel)

    env.detect(monkeypatch, detect)
    env.asset = WAVE
    _, answer = env.queue(**env.settings(align="fit", seed=1))

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    assert seen and set(seen) == {1}


@needs_ffmpeg
def test_a_movement_other_than_the_one_shown_is_refused(env: Env) -> None:
    env.asset = WAVE
    _, answer = env.ask(**env.settings(motion_sha256="0" * 64))

    assert answer.outcome != "applied" and _drawn(env) == []


# -- the drawing ------------------------------------------------------------------------------------------------------


def test_a_shorter_clip_holds_the_whole_movement() -> None:
    movement = MOVEMENTS["wave"]
    short = ready_made._poses(WAVE, BASE_SIZE, 49)

    assert len(short) == 49
    assert ready_made._poses(WAVE, BASE_SIZE, FRAMES) == movement_keypoints(movement)
    assert short[-1] == movement_keypoints(movement)[-1]


# -- where it is offered ----------------------------------------------------------------------------------------------


def test_only_an_engine_that_sees_the_frames_as_they_are_takes_a_stick_figure(isolated) -> None:
    controller = workflow_controller.VideoWorkflowController(app_controller=None)
    said = {}
    for item in controller.list_workflow_specs():
        spec = controller._workflow_registry.get(item["workflow_id"], item["workflow_version"])
        said[item["workflow_id"]] = ready_made.engine_refusal(spec)

    assert said[ANIMATE2] == ""
    refused = [reason for reason in said.values() if reason]
    assert refused and all(reason.endswith(".") for reason in refused)


@needs_ffmpeg
def test_the_picker_says_why_another_engine_cannot_use_it(env: Env) -> None:
    other = next(
        item
        for item in env.controller.list_workflow_specs()
        if ready_made.engine_refusal(
            env.controller._workflow_registry.get(item["workflow_id"], item["workflow_version"])
        )
    )

    plan = env.controller.plan_motion_library_handoff(
        WAVE, other["workflow_id"], other["workflow_version"], start_picture=str(env.image)
    )

    assert not plan.ok and plan.refusal and _drawn(env) == []


@needs_ffmpeg
def test_a_start_picture_is_needed_first(env: Env) -> None:
    engine = follow_engine(env.controller)
    plan = env.controller.plan_motion_library_handoff(
        WAVE, engine.workflow_id, engine.workflow_version
    )

    assert not plan.ok and "start picture" in plan.refusal


@needs_ffmpeg
def test_without_a_form_the_picker_does_not_offer_them(env: Env) -> None:
    runner = ManualRunner()
    session = MotionLibrarySession(
        ports=motion_library_ports(lambda: env.controller),
        runner=runner,
        on_change=lambda: None,
    )
    session.refresh()
    runner.run_all()

    rows = [row.asset_id for row in session.view().rows]
    assert rows == [env.asset]
    session.set_query(SearchQuery(text="wave"))
    assert [row.asset_id for row in session.view().rows] == [env.asset]


# -- the character's start picture ------------------------------------------------------------------------------------


def _picture(path: Path, color: str) -> Path:
    Image.new("RGB", (48, 64), color).save(path)
    return path


def test_the_first_reference_picture_is_the_start_picture(tmp_path: Path) -> None:
    from tests.app.test_phone_characters import made

    shelf = CharacterShelf(GenerationProfileStore(tmp_path / "profiles"))
    character = made(shelf, tmp_path)
    first = start_picture(character)

    section = character_starts_section(shelf)
    validate_def(dict(section.body), "section_body_character_starts")
    assert first is not None
    assert section.body["starts"] == [
        {"id": character.character_id, "name": character.name, "sha256": first.sha256}
    ]
    path = shelf.start_picture_path(character)
    assert path is not None and path.is_file()
    _picture(path, "red")
    assert shelf.start_picture_path(character) is None, "a changed file is not used"


def test_a_character_without_pictures_has_no_start() -> None:
    assert start_picture(SimpleNamespace(references=())) is None  # type: ignore[arg-type]
