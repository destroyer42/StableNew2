# ruff: noqa: F811 - the imported fixtures are named again as test parameters
"""PHONE-AI-RETRY on the PC: the offer of the uncensored model after a refusal, and the one press that takes it.

Hermetic, as ``test_phone_control_assist``: a fake of the PC's AI Assist service, which judges the offer with the
desktop's own rule over invented Remote Preview settings. No model is loaded and nothing is sent anywhere.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.ai_assist.contracts import AssistOutcome, OutcomeCode
from src.ai_assist.remote_preview import (
    DEFAULT_MODEL,
    ENDPOINT,
    RUNTIME_VERSION,
    UNCENSORED_MODEL,
    RemoteApproval,
    RemoteSettings,
)
from src.ai_assist.service import Submission
from src.app.phone_control.assist import BUSY_SECONDS, REFUSED_SECONDS
from src.app.phone_control.plan import ActionRefused, StillWorking
from src.app.review_gateway_protocol import ControlRequest
from src.app.review_gateway_sync import ASSIST_RETRY_FEATURE
from src.controller.app_controller_services.ai_assist_integration import AiAssistIntegration
from tests.app.test_phone_control_assist import (
    SEEN,
    FakeAssist,
    env,  # noqa: F401 - the fixture
    hold_back,  # noqa: F401 - the fixture
    refused,
    save_look,
)
from tests.app.test_phone_control_pack_variations import (
    answer,
    asking,  # noqa: F401 - the fixture
)
from tests.app.test_phone_control_packs import site  # noqa: F401 - the fixture
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture
from tests.helpers.review_gateway_fakes import validate_def

APPROVAL = RemoteApproval(ENDPOINT, UNCENSORED_MODEL, "a" * 64, RUNTIME_VERSION)
APPROVED = RemoteSettings(preferred=True, approvals=(APPROVAL,))


class RetryAssist(FakeAssist):
    """The fake service, with the desktop's rule for the offer and a note of each request's ``one_off``."""

    refusal_retry_model = AiAssistIntegration.refusal_retry_model

    def __init__(self) -> None:
        super().__init__()
        self.settings = APPROVED
        self.one_offs: list = []
        self._remote = SimpleNamespace(settings=lambda: self.settings)

    def submit(self, request, on_done, *, one_off=None) -> Submission:
        self.one_offs.append(one_off)
        return super().submit(request, on_done)

    def decline(self, model: str = DEFAULT_MODEL, provider: str = "remote") -> None:
        self.fail(OutcomeCode.REFUSED_BY_MODEL, provider=provider, model_name=model)


def use_retry_assist(env) -> RetryAssist:
    env.ai = env.app.ai_assist = RetryAssist()
    env.gateway.features = (*env.gateway.features, ASSIST_RETRY_FEATURE)
    return env.ai


@pytest.fixture
def phone(env):
    use_retry_assist(env)
    return env


def result_of(ack: dict) -> dict:
    return ack["receipt"].get("result", {}).get("assist", {})


def declined(env, ask: str = "rework_advice", target: str = "another_model", **params) -> dict:
    """One ask the model refuses; what the phone is told."""

    record = env.ask(ask, target, **params)
    assert env.acks_for(record) == []
    env.ai.decline()
    [ack] = env.acks_for(record)
    return result_of(ack)


def pressed(env, ask: str = "rework_advice", target: str = "another_model", **params) -> dict:
    return env.ask(ask, target, retry="uncensored", **params)


def sends_nothing(env, **params) -> None:
    before = len(env.ai.requests)
    record = pressed(env, **params)

    [ack] = env.acks_for(record)

    assert refused(ack) == ("action_unavailable", "assist_unavailable", "retry_gone")
    assert "retry" not in result_of(ack)
    validate_def(result_of(ack), "control_result_assist")
    assert len(env.ai.requests) == before


ASKED = [
    ("rework_advice", "another_model", {"text": "wanted more contrast", "settings": {"cfg": 9}}),
    ("prompt_rewrite", "prompt_edit", {"settings": {"positive": "a red barn"}}),
]


@pytest.mark.parametrize("ask, target, params", ASKED)
def test_the_press_sends_exactly_the_refused_question_to_the_uncensored_model(
    phone, ask, target, params
):
    told = declined(phone, ask, target, **params)

    assert (told["unavailable"], told["retry"]) == ("refused", "uncensored")
    validate_def(told, "control_result_assist")
    assert phone.ai.one_offs == [None], "nothing is retried by itself"

    record = pressed(phone, ask, target, **params)
    assert phone.acks_for(record) == []
    first, second = phone.ai.requests
    assert second.request_id != first.request_id
    assert second == replace(first, request_id=second.request_id)
    assert phone.ai.one_offs == [None, APPROVAL]

    if ask == "prompt_rewrite":
        phone.ai.rewrite("a weathered red barn in golden light")
    else:
        phone.ai.advise(("steps", "40", "More detail."))
    [ack] = phone.acks_for(record)
    assert ack["outcome"] == "applied" and result_of(ack)["suggestions"]
    assert phone.submitted == [], "an answer never queues"


def test_variation_ideas_are_retried_the_same_way(asking):
    ai = RetryAssist()
    asking.site.app.ai_assist = asking.ai = ai
    with pytest.raises(StillWorking):
        asking.ask(text="colder weather")
    ai.decline()
    with pytest.raises(ActionRefused) as first:
        asking.ask(text="colder weather")
    assert first.value.result["retry"] == "uncensored"

    with pytest.raises(StillWorking):
        asking.ask(text="colder weather", retry="uncensored")

    before, after = ai.requests
    assert after == replace(before, request_id=after.request_id) and after != before
    assert ai.one_offs == [None, APPROVAL]
    answer(ai, slot_values=())


def test_a_pack_row_that_changed_is_not_retried(asking):
    ai = RetryAssist()
    asking.site.app.ai_assist = asking.ai = ai
    with pytest.raises(StillWorking):
        asking.ask()
    ai.decline()
    with pytest.raises(ActionRefused):
        asking.ask()

    for changed in (
        {"target": {**asking.site.target, "digest": "0" * 64}},
        {"row": 9},
        {"settings": {"positive": "another barn"}},
    ):
        with pytest.raises(ActionRefused) as found:
            asking.ask(retry="uncensored", **changed)
        assert found.value.result["unavailable"] == "retry_gone", changed

    assert len(ai.requests) == 1


def test_the_finding_frozen_in_the_refused_question_goes_with_it(phone, hold_back):
    save_look(phone)
    declined(phone)
    save_look(phone, findings=(("Face", "bottom_left"),))  # a newer look since the refusal

    pressed(phone)
    phone.sync.run_cycle()

    assert [request.advice_findings for request in phone.ai.requests] == [SEEN, SEEN]


@pytest.mark.parametrize(
    "settings, model, provider",
    [
        (RemoteSettings(preferred=False, approvals=(APPROVAL,)), DEFAULT_MODEL, "remote"),
        (RemoteSettings(preferred=True), DEFAULT_MODEL, "remote"),
        (APPROVED, UNCENSORED_MODEL, "remote"),
        (APPROVED, DEFAULT_MODEL, "local"),
    ],
    ids=["preview_off", "not_approved", "already_uncensored", "not_remote"],
)
def test_no_offer_where_the_desktop_would_make_none(phone, settings, model, provider):
    phone.ai.settings = settings
    record = phone.ask()
    phone.acks_for(record)
    phone.ai.decline(model, provider)

    [ack] = phone.acks_for(record)

    assert result_of(ack)["unavailable"] == "refused" and "retry" not in result_of(ack)
    sends_nothing(phone)


def test_an_answer_that_is_no_refusal_is_not_offered_the_retry(phone):
    record = phone.ask()
    phone.acks_for(record)
    phone.ai.fail(OutcomeCode.MALFORMED, provider="remote", model_name=DEFAULT_MODEL)

    assert "retry" not in result_of(phone.acks_for(record)[0])


def test_motion_ideas_are_never_offered_the_retry(phone):
    told = declined(phone, "motion_ideas", "make_video")

    assert told["unavailable"] == "refused" and "retry" not in told
    sends_nothing(phone, ask="motion_ideas", target="make_video")


def test_a_gateway_without_the_retry_is_told_exactly_what_it_was_before(phone):
    phone.gateway.features = tuple(
        name for name in phone.gateway.features if name != ASSIST_RETRY_FEATURE
    )

    assert declined(phone) == {
        "ask": "rework_advice",
        "for": "another_model",
        "unavailable": "refused",
    }
    record = phone.ask(text="never refused", retry="uncensored")
    assert result_of(phone.acks_for(record)[0])["unavailable"] == "no_answer"


def test_an_older_pc_setup_without_the_rule_offers_nothing(env):
    env.gateway.features = (*env.gateway.features, ASSIST_RETRY_FEATURE)
    record = env.ask()
    env.acks_for(record)
    env.ai.fail(OutcomeCode.REFUSED_BY_MODEL, provider="remote", model_name=DEFAULT_MODEL)

    assert "retry" not in result_of(env.acks_for(record)[0])


def test_a_question_that_was_never_refused_cannot_be_retried(phone):
    sends_nothing(phone)


def test_a_refusal_is_forgotten_after_a_while(phone):
    declined(phone)
    phone.ticks.now += REFUSED_SECONDS + 1

    sends_nothing(phone)


@pytest.mark.parametrize(
    "changed",
    [{"text": "other words"}, {"settings": {"cfg": 3}}, {"target": "upscale"}],
    ids=["words", "setting", "form"],
)
def test_other_words_or_another_form_are_not_the_refused_question(phone, changed):
    declined(phone)

    sends_nothing(phone, **changed)


def test_a_form_the_pc_now_describes_differently_is_not_retried(phone, monkeypatch):
    declined(phone)
    described = phone.handler._descriptor_set

    def changed(context, target):
        found = described(context, target)
        return {**found, "settings": [*found["settings"], {"key": "new_one", "kind": "number"}]}

    monkeypatch.setattr(phone.handler, "_descriptor_set", changed)

    sends_nothing(phone)


def test_an_approval_that_is_gone_at_the_press_sends_nothing(phone):
    declined(phone)
    phone.ai.settings = RemoteSettings(preferred=True)

    sends_nothing(phone)


def test_an_approval_the_service_no_longer_takes_is_said_as_gone(phone):
    declined(phone)
    record = pressed(phone)
    phone.acks_for(record)
    phone.ai.fail(OutcomeCode.INTEGRITY_FAILED, "remote_approval_required")

    assert refused(phone.acks_for(record)[0])[2] == "retry_gone"


def test_ask_again_goes_to_the_normal_model_and_ends_the_offer(phone):
    declined(phone)
    again = phone.ask()
    assert phone.acks_for(again) == []
    assert phone.ai.one_offs == [None, None]
    phone.ai.fail(OutcomeCode.TIMEOUT)
    phone.acks_for(again)

    sends_nothing(phone)


@pytest.mark.parametrize("model", [UNCENSORED_MODEL, DEFAULT_MODEL])
def test_a_second_refusal_is_not_offered_again(phone, model):
    declined(phone)
    record = pressed(phone)
    phone.acks_for(record)
    phone.ai.decline(model)

    [ack] = phone.acks_for(record)

    assert result_of(ack)["unavailable"] == "refused" and "retry" not in result_of(ack)
    sends_nothing(phone)


def test_a_busy_worker_is_waited_for_and_the_approval_checked_at_each_try(phone):
    declined(phone)
    phone.ai.refuse = OutcomeCode.BUSY
    record = pressed(phone)
    assert phone.acks_for(record) == []
    phone.ai.refuse = None
    assert phone.acks_for(record) == []
    assert phone.ai.one_offs == [None, APPROVAL, APPROVAL]
    phone.ai.advise(("steps", "40", "More detail."))
    assert phone.acks_for(record)[0]["outcome"] == "applied"


def test_a_retry_that_stays_busy_ends_as_any_ask_does(phone):
    declined(phone)
    phone.ai.refuse = OutcomeCode.BUSY
    record = pressed(phone)
    phone.acks_for(record)
    phone.ticks.now += BUSY_SECONDS + 1

    assert refused(phone.acks_for(record)[0])[2] == "busy"


def test_only_the_one_closed_word_asks_for_a_retry(phone):
    request = ControlRequest(
        "assist",
        "prepare",
        phone.item,
        {"ask": "rework_advice", "for": "another_model", "retry": UNCENSORED_MODEL},
    )

    with pytest.raises(ActionRefused) as found:
        picture = (phone.image, phone.sha)
        phone.handler.compile(SimpleNamespace(app=phone.app), request, picture, lambda: 1)

    assert found.value.detail == "choice_unavailable" and phone.ai.requests == []


def test_a_rule_that_fails_offers_nothing_and_no_words_reach_the_log(phone, caplog):
    def broken(outcome: AssistOutcome):
        raise RuntimeError("wanted more contrast, a red barn")

    phone.ai.refusal_retry_model = broken
    caplog.set_level(logging.DEBUG)

    told = declined(phone, text="wanted more contrast")

    assert "retry" not in told
    assert "contrast" not in caplog.text and "red barn" not in caplog.text
