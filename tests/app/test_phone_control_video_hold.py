"""VIDEO-BACKEND-HOLD-RECHECK: the phone's view of the held video backend, and its "Try again".

Hermetic, on the queue test environment: a real ``JobService`` and queue, with the video-backend hold placed by the same
module that places it in the app. An older gateway must still be sent a line it knows.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.app.phone_control import queue_ops
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_queue import (
    STRAY_FEATURE,
    VIDEO_HOLD_FEATURE,
    _held,
    queue_section,
)
from src.app.review_gateway_protocol import utc_now
from src.controller.video_backend_hold import (
    HOLD_OWNER,
    HOLD_REASON,
    HOLD_REMEDY,
    VideoBackendHold,
)
from src.utils.stray_engine_process import STOPPED, StrayEngine
from tests.app.test_phone_control_queue import QueueEnv, refused
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture
def env(tmp_path):
    environment = QueueEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def hold_the_video_backend(env) -> VideoBackendHold:
    """Place the hold as ``VideoBackendHold`` does, and give the service the call the phone and the PC share."""

    queue = env.jobs.job_queue
    assert queue.hold_admission_dispatch(reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER)
    hold = VideoBackendHold(queue)
    env.jobs.webui_outage = SimpleNamespace(try_video_backend_again=hold.try_again)
    return hold


def body(env, *, video: bool) -> dict:
    payload = envelope(
        queue_section(env.app, batch=True, runtime=True, inbox=True, video=video), utc_now()
    )
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    return payload["body"]


def test_a_gateway_that_lists_the_feature_is_told_what_happened_and_what_to_do(env):
    env.add("clip")
    hold_the_video_backend(env)

    shown = body(env, video=True)

    assert shown["held"] == "video"
    assert shown["held_reason"] == f"{HOLD_REASON}. {HOLD_REMEDY}"
    assert "GPU looks fine" in shown["held_reason"]


def test_an_older_gateway_is_still_sent_a_line_it_knows(env):
    env.add("clip")
    hold_the_video_backend(env)

    older = body(env, video=False)

    assert older["held"] == "gpu"
    assert "held_reason" not in older


def test_another_until_restart_hold_keeps_its_gpu_line(env):
    env.add("clip")
    env.jobs.job_queue.hold_admission_dispatch(reason="something else", until_restart=True)

    assert _held(env.jobs.job_queue, runtime=True, video=True) == "gpu"


def test_a_gpu_quarantine_is_shown_as_the_gpu_and_try_again_is_refused(env):
    env.add("clip")
    hold_the_video_backend(env)
    env.jobs.job_queue.quarantine_gpu_dispatch({"incident_id": "gpu-test"})

    assert body(env, video=True)["held"] == "gpu"
    record = env.control("queue_op", {}, op="try_again")
    assert refused(env.answer(record))[1] == "no_change"
    assert env.jobs.job_queue.is_gpu_quarantined()


def test_try_again_releases_the_hold_through_the_shared_call(env):
    env.add("clip")
    hold_the_video_backend(env)

    env.do("try_again")

    assert env.jobs.job_queue.admission_hold_info() is None
    assert body(env, video=True)["held"] == ""


def test_try_again_without_a_hold_changes_nothing(env):
    env.add("clip")

    record = env.control("queue_op", {}, op="try_again")

    assert refused(env.answer(record))[1] == "no_change"


@pytest.mark.parametrize("target", [{"job": "clip"}, {"batch": "0123456789abcdef0123456789abcdef"}])
def test_try_again_takes_no_target(env, target):
    env.add("clip")
    hold_the_video_backend(env)

    record = env.control("queue_op", target, op="try_again")

    assert refused(env.answer(record))[1] == "operation_unsupported"
    assert env.jobs.job_queue.admission_hold_info() is not None


def test_the_video_tier_is_for_gateways_that_list_the_feature(env):
    sources = queue_ops.HANDLER.section_sources(ControlContext(app=env.app, ledger=env.ledger))

    tiers = {source.feature: source for source in sources if source.feature == VIDEO_HOLD_FEATURE}
    assert tiers[VIDEO_HOLD_FEATURE].build._video is True
    older = [source for source in sources if source.without == VIDEO_HOLD_FEATURE]
    assert len(older) == 1 and older[0].build._video is False


STRAY = StrayEngine("Forge", 4711, 1000.0, 2048)


def offer_a_leftover_engine(env, outcome: str = STOPPED) -> list[tuple[int, float]]:
    hold_the_video_backend(env)
    stopped: list[tuple[int, float]] = []

    def stop(pid: int, created: float) -> str:
        stopped.append((pid, created))
        return outcome

    env.jobs.webui_outage.first_aid = SimpleNamespace(stray=lambda: STRAY, stop_stray=stop)
    return stopped


def stray_body(env, *, stray: bool) -> dict:
    section = queue_section(env.app, batch=True, runtime=True, inbox=True, video=True, stray=stray)
    payload = envelope(section, utc_now())
    validate_def(payload["body"], "section_body_queue")
    return payload["body"]


def test_the_leftover_engine_is_shown_beside_the_hold_to_a_gateway_that_takes_it(env):
    env.add("clip")
    assert "stray" not in stray_body(env, stray=True)
    offer_a_leftover_engine(env)

    assert "Forge left over from an earlier StableNew" in stray_body(env, stray=True)["stray"]
    assert "stray" not in stray_body(env, stray=False)
    sources = queue_ops.HANDLER.section_sources(ControlContext(app=env.app, ledger=env.ledger))
    (source,) = [source for source in sources if source.feature == STRAY_FEATURE]
    assert "stray" in source.build()[0].body


def test_stop_stray_stops_the_shown_engine_once_confirmed_and_keeps_the_hold(env):
    env.add("clip")
    stopped = offer_a_leftover_engine(env)

    record = env.control("queue_op", {}, op="stop_stray")
    env.answer(record)
    assert stopped == []  # prepared only

    env.do("stop_stray")
    assert stopped == [(4711, 1000.0)]
    assert env.jobs.job_queue.admission_hold_info() is not None


def test_stop_stray_with_nothing_left_over_is_refused(env):
    env.add("clip")
    hold_the_video_backend(env)

    record = env.control("queue_op", {}, op="stop_stray")

    assert refused(env.answer(record))[1] == "choice_unavailable"
