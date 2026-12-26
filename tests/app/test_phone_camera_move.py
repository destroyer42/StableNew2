"""UNI3C-MORE-MOVES on the PC: the engine's ``supports`` token and Make Video with a camera move from the phone."""

from __future__ import annotations

import pytest

from src.app.phone_control import clip_camera, clips
from src.app.phone_control.sections_engines import engines_section
from src.pipeline.njr_core_v26 import thaw_json
from src.video import camera_guide
from src.video.workflow_catalog_wan_a14b_camera import WAN_A14B_CAMERA_ID
from tests.app.test_phone_control_clips import STANDARD_ID, TICK, Env
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture(autouse=True)
def _fakes(monkeypatch, tmp_path):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)
    monkeypatch.setattr(camera_guide, "depth_model_dir", lambda: tmp_path)


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def test_the_camera_engine_says_it_takes_a_move() -> None:
    body = dict(engines_section(helpers=True).body)
    validate_def(body, "section_body_engines")

    takes = {e["id"] for e in body["engines"] if clip_camera.SUPPORTS_TOKEN in e["supports"]}

    assert takes == {WAN_A14B_CAMERA_ID}


def test_make_video_freezes_the_move_as_the_pc_form_would(env) -> None:
    summary, answer = env.queue(
        "make_video",
        settings={
            "workflow_id": WAN_A14B_CAMERA_ID,
            "seed": 42,
            "camera_move": "truck_left",
            **TICK,
        },
    )

    assert answer.outcome == "applied", (answer.reason, answer.receipt)
    ((job,),) = env.submitted
    frozen = thaw_json(job.config)["video_workflow"]["operator_controls"]
    assert frozen == {"camera_move": "truck_left", "camera_distance": 0.65, "camera_speed": 1.0}


@pytest.mark.parametrize(
    ("settings", "words"),
    [
        (
            {"workflow_id": WAN_A14B_CAMERA_ID, "camera_move": "dolly_in", "camera_distance": 1.5},
            "How far for Dolly in",
        ),
        ({"workflow_id": STANDARD_ID, "camera_move": "dolly_in"}, "takes no camera move"),
    ],
)
def test_a_move_the_engine_cannot_make_is_refused_in_words(env, settings, words) -> None:
    _record, answer = env.ask("make_video", settings={**settings, **TICK})

    assert answer.outcome == "refused" and not env.submitted
    assert words in answer.receipt["settings"]["hint"]
