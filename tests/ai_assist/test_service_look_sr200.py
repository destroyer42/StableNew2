"""SMART-REVIEW-200: ``AiAssistService.look``, the seat of an automatic look, over a fake worker. The owner's ask always
goes first, and the look never shows as the owner's own running request."""

from __future__ import annotations

import json
import threading
from dataclasses import replace

import pytest

from src.ai_assist.contracts import AssistRequest, OutcomeCode, SuggestionKind
from src.ai_assist.remote import RemoteState
from src.ai_assist.remote_preview import (
    ENDPOINT,
    RUNTIME_VERSION,
    UNCENSORED_MODEL,
    RemoteApproval,
    disable_remote_preview,
    select_remote_model,
    write_remote_approval,
)

from .test_image_review import CLEAN, REFUSED, generate_calls, request
from .test_remote_preview import APPROVAL, LFM, REWRITE, Worker, assist_request, service_for

UNCENSORED = RemoteApproval(ENDPOINT, UNCENSORED_MODEL, "c" * 64, RUNTIME_VERSION)


@pytest.fixture
def worker() -> Worker:
    made = Worker()
    made.output = json.dumps(CLEAN)
    return made


class Running:
    """A look that is waiting for the worker's answer on its own thread."""

    def __init__(self, service, worker: Worker) -> None:
        self.entered, self.release = threading.Event(), threading.Event()
        self.outcomes = []
        self.worker = worker

        def wait(_token) -> None:
            worker.before_response = lambda _token: None  # only the look waits
            self.entered.set()
            assert self.release.wait(10)

        worker.before_response = wait
        self.thread = threading.Thread(
            target=lambda: self.outcomes.append(service.look(request(), APPROVAL)), daemon=True
        )
        self.thread.start()
        assert self.entered.wait(10)

    def finish(self):
        self.release.set()
        self.thread.join(10)
        assert not self.thread.is_alive()
        return self.outcomes[0]


def test_a_look_sends_the_picture_and_the_chosen_keep_alive(installation, worker) -> None:
    service, spy, _remote = service_for(installation, worker)
    assert service.look(request(), APPROVAL, keep_alive=30).ok
    assert service.look(request(), APPROVAL).ok
    assert service.run(request()).ok
    assert [json.loads(b)["keep_alive"] for b in generate_calls(worker)] == [30, 0, 0]
    assert spy.calls == 0


def test_an_owner_ask_cancels_the_running_look_and_is_never_busy(installation, worker) -> None:
    service, _spy, remote = service_for(installation, worker)
    running = Running(service, worker)
    assert not service.busy and remote.state() is not RemoteState.RUNNING

    worker.output = json.dumps(REWRITE)
    owner = service.run(assist_request())  # answered while the look is still unwinding
    assert owner.ok and not running.outcomes
    assert running.finish().code is OutcomeCode.CANCELLED

    worker.output = json.dumps(CLEAN)
    assert service.look(request(), APPROVAL).ok  # the seat is free again


def test_a_desktop_submit_goes_ahead_of_a_look_too(installation, worker) -> None:
    service, _spy, _remote = service_for(installation, worker)
    running = Running(service, worker)
    worker.output = json.dumps(REWRITE)
    done, answers = threading.Event(), []
    submission = service.submit(assist_request(), lambda out: (answers.append(out), done.set()))
    assert submission.accepted and done.wait(10) and answers[0].ok
    assert running.finish().code is OutcomeCode.CANCELLED


def test_a_look_is_refused_while_the_owner_waits_and_never_cancels_them(
    installation, worker
) -> None:
    service, _spy, _remote = service_for(installation, worker)
    entered, release, done, answers = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
        [],
    )
    worker.output = json.dumps(REWRITE)

    def wait(_token) -> None:
        entered.set()
        assert release.wait(10)

    worker.before_response = wait
    assert service.submit(assist_request(), lambda out: (answers.append(out), done.set())).accepted
    assert entered.wait(10)
    assert service.look(request(), APPROVAL).code is OutcomeCode.BUSY
    service.cancel_look()
    release.set()
    assert done.wait(10) and answers[0].ok
    assert len(generate_calls(worker)) == 1


def test_a_look_gives_way_to_a_touch_up_on_the_worker(installation, worker) -> None:
    service, _spy, _remote = service_for(installation, worker)
    service._worker_busy = lambda: True
    outcome = service.look(request(), APPROVAL)
    assert (outcome.code, outcome.reason) == (
        OutcomeCode.GENERATION_ACTIVE,
        "worker_touchup_running",
    )
    assert not worker.calls


def test_a_look_needs_preview_on_and_exactly_the_approved_model(installation, worker) -> None:
    service, _spy, _remote = service_for(installation, worker)
    for approval in (UNCENSORED, replace(APPROVAL, digest="d" * 64)):
        assert service.look(request(), approval).reason == "remote_approval_required"
    disable_remote_preview(installation.root)
    assert service.look(request(), APPROVAL).reason == "remote_approval_required"
    text = AssistRequest("t", SuggestionKind.PROMPT_REWRITE, "a barn")
    assert service.look(text, APPROVAL).code is OutcomeCode.INVALID_REQUEST
    assert not worker.calls


def test_the_uncensored_model_may_review_a_picture_but_not_give_motion_ideas(
    installation, worker
) -> None:
    service, spy, remote = service_for(installation, worker)
    write_remote_approval(installation.root, UNCENSORED)
    worker.other_models = [{"name": UNCENSORED.model, "digest": UNCENSORED.digest}]
    worker.reply_model = UNCENSORED.model_reference
    assert service.look(request(), UNCENSORED).ok
    assert remote.settings().approval == APPROVAL  # the owner's chosen text model did not change

    sent = len(generate_calls(worker))
    ideas = AssistRequest(
        "m", SuggestionKind.MOTION_IDEAS, "a barn", image_jpeg=request().image_jpeg
    )
    select_remote_model(installation.root, UNCENSORED)
    result = service.run(ideas)
    assert result.reason == "image_model_unsupported"
    assert len(generate_calls(worker)) == sent and spy.calls == 0


def test_a_model_without_eyes_gets_no_picture(installation, worker) -> None:
    service, _spy, _remote = service_for(installation, worker)
    write_remote_approval(installation.root, LFM)
    worker.other_models = [{"name": LFM.model, "digest": LFM.digest}]
    assert service.look(request(), LFM).reason == "image_model_unsupported"
    assert not generate_calls(worker)


def test_a_decline_comes_back_as_a_decline_and_no_second_model_is_asked(
    installation, worker
) -> None:
    service, spy, _remote = service_for(installation, worker)
    worker.output = json.dumps(REFUSED)
    outcome = service.look(request(), APPROVAL)
    assert (outcome.code, outcome.reason) == (OutcomeCode.REFUSED_BY_MODEL, "refused_declined")
    assert len(generate_calls(worker)) == 1 and spy.calls == 0


def test_a_worker_that_is_away_is_an_outcome_and_never_the_local_runtime(
    installation, worker
) -> None:
    service, spy, _remote = service_for(installation, worker)
    worker.failures["/api/version"] = "remote_disconnected"
    outcome = service.look(request(), APPROVAL)
    assert outcome.code is OutcomeCode.UNAVAILABLE and spy.calls == 0


def test_shutdown_cancels_the_look_and_waits_for_it(installation, worker) -> None:
    service, _spy, _remote = service_for(installation, worker)
    running = Running(service, worker)
    service.begin_shutdown()
    assert service.shutdown(0.05) is False
    assert running.finish().code is OutcomeCode.CANCELLED
    assert service.shutdown(5.0) is True
    assert service.look(request(), APPROVAL).reason == "service_closed"
