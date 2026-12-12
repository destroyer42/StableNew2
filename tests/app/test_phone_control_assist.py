"""PHONE-CONTROL P7 (CTL-ASSIST): the ``assist`` control, answered from a fake of the PC's AI Assist service.

Hermetic: no model is loaded and nothing runs on the GPU. The fake service records each request and answers when the
test says so; the fake gateway validates every PC payload against the schema; admission goes through the real
``JobService``, which must never be asked for anything.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistOutcome,
    AssistSuggestion,
    OutcomeCode,
    SettingAdvice,
    SuggestionKind,
)
from src.ai_assist.service import Submission
from src.ai_assist.status import READINESS
from src.app.phone_control import assist, registry
from src.app.phone_control.assist import (
    ANSWER_SECONDS,
    BUSY_SECONDS,
    READY_FEATURE,
    AssistHandler,
    advice_suggestions,
    vocabulary,
)
from src.app.phone_control.plan import ControlContext
from src.app.review_gateway_actions import GatewayActions
from src.app.review_gateway_apply import RecordApplier
from src.app.review_gateway_sync import ASSIST_READY_FEATURE
from src.app.site_phone_queue import gateway_owner
from tests.app.test_phone_control_flow import ControlEnv


class FakeAssist:
    """Stands for ``AppController.ai_assist``: records requests; answers only when told."""

    def __init__(self) -> None:
        self.requests: list = []
        self.waiting: list = []
        self.cancelled: list[str] = []
        self.refuse: OutcomeCode | None = None

    def submit(self, request, on_done, **_kwargs) -> Submission:
        self.requests.append(request)
        if self.refuse is not None:
            return Submission(False, AssistOutcome(self.refuse, request.request_id, "fake"))
        self.waiting.append((request, on_done))
        return Submission(True)

    def cancel(self, request_id: str) -> bool:
        self.cancelled.append(request_id)
        return True

    def advise(self, *entries: tuple[str, str, str], provider: str = "local") -> None:
        request, on_done = self.waiting.pop(0)
        suggestion = AssistSuggestion(
            SUGGESTION_SCHEMA_ID,
            SuggestionKind.REWORK_ADVICE,
            request.request_id,
            setting_advice=tuple(SettingAdvice(*entry) for entry in entries),
        )
        on_done(
            AssistOutcome(
                OutcomeCode.SUGGESTION,
                request.request_id,
                suggestion=suggestion,
                details={"provider": provider, "trust_tier": "preview"},
            )
        )

    def rewrite(self, positive: str, negative: str = "blurry") -> None:
        request, on_done = self.waiting.pop(0)
        suggestion = AssistSuggestion(
            SUGGESTION_SCHEMA_ID,
            SuggestionKind.PROMPT_REWRITE,
            request.request_id,
            positive_text=positive,
            negative_text=negative,
            changes=("added_detail",),
        )
        on_done(AssistOutcome(OutcomeCode.SUGGESTION, request.request_id, suggestion=suggestion))

    def fail(self, code: OutcomeCode, reason: str = "fake", **details) -> None:
        request, on_done = self.waiting.pop(0)
        on_done(AssistOutcome(code, request.request_id, reason, details=details))


class FakeHost:
    """What the picture recorded, as ``PhonePreviewHost`` reads it."""

    def gateway_samplers(self):
        return ["Euler a", "DPM++ 2M"]

    def gateway_recorded(self, path):
        return {
            "stage_manifest": {
                "stage": "img2img",
                "config": {
                    "cfg_scale": 7,
                    "steps": 28,
                    "denoising_strength": 0.35,
                    "sampler_name": "Euler a",
                },
                "seeds": {"final_seed": 1234},
            }
        }

    def image_baseline(self, path):
        return {"prompt": "a red barn in a field", "negative_prompt": "blurry"}


class Ticks:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class AssistEnv(ControlEnv):
    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.ai = FakeAssist()
        self.app = type("App", (), {})()
        self.app.ai_assist = self.ai
        self.ticks = Ticks()
        self.handler = AssistHandler(clock=self.ticks)
        context = ControlContext(app=self.app, host=FakeHost(), ledger=self.ledger)
        self.actions = GatewayActions(
            self.ledger,
            self.compiler,
            lambda *args: pytest.fail("an AI answer admitted a job"),
            owner_of=gateway_owner,
            clock=self.clock,
            admitted=lambda owner, receipt: [],
            controls={**registry.CONTROLS, "assist": self.handler},
            context=context,
        )
        self.sync._applier = RecordApplier(
            self.ledger,
            self.root,
            tmp_path / "learning.jsonl",
            active_inputs=set,
            actions=self.actions,
        )

    @property
    def item(self) -> dict:
        return {"item": {"library_id": self.library_id, "sha256": self.sha}}

    def ask(self, ask: str = "rework_advice", target: str = "another_model", **params) -> dict:
        return self.control("assist", self.item, ask=ask, **{"for": target}, **params)

    def acks_for(self, record: dict) -> list[dict]:
        self.sync.run_cycle()
        return [ack for ack in self.gateway.acks if ack["record_id"] == record["record_id"]]


@pytest.fixture
def env(tmp_path):
    environment = AssistEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def refused(ack: dict) -> tuple[str, str, str]:
    assert ack["outcome"] == "refused", ack
    return (
        ack["reason_code"],
        ack["receipt"]["detail"],
        ack["receipt"].get("result", {}).get("assist", {}).get("unavailable", ""),
    )


# -- What next? -----------------------------------------------------------------------------------------------------


def test_what_next_waits_for_the_worker_then_answers_checked_suggestions_and_queues_nothing(env):
    record = env.ask(text="wanted more contrast", settings={"denoise": 0.55})

    assert env.acks_for(record) == [], "the record stays unanswered while the worker has it"
    [request] = env.ai.requests
    assert request.kind is SuggestionKind.REWORK_ADVICE
    assert request.goal_text == "wanted more contrast"
    assert request.positive_text == "a red barn in a field" and not request.image_jpeg
    lines = dict(request.setting_lines)
    assert set(lines) == {"denoise", "cfg", "steps", "sampler", "seed", "prompt_extra"}
    assert "this picture 7" in lines["cfg"] and "from 1 to 15" in lines["cfg"]
    assert "tried 0.55" in lines["denoise"] and "this picture 0.35" in lines["denoise"]
    assert "one of: Euler a | DPM++ 2M" in lines["sampler"]

    env.ai.advise(
        ("cfg", "9", "Higher CFG follows the prompt more strongly."),
        ("denoise", "1.7", "Let the picture change more."),
        ("sampler", "dpm++ 2m", "A sharper sampler."),
    )
    [ack] = env.acks_for(record)

    assert ack["outcome"] == "applied"
    summary = ack["receipt"]["action_summary"]
    assert (summary["title"], summary["job_count"], summary["queue_position"]) == (
        "What next?",
        0,
        "none",
    )
    assert "Nothing is queued until you do." in summary["lines"]
    answer = ack["receipt"]["result"]["assist"]
    assert (answer["ask"], answer["for"], answer["said"]) == (
        "rework_advice",
        "another_model",
        "wanted more contrast",
    )
    assert answer["by"] == "local" and answer["preview"] is True
    assert answer["suggestions"] == [
        {
            "values": {"cfg": 9.0},
            "label": "CFG 7 → 9",
            "why": "Higher CFG follows the prompt more strongly.",
        },
        {
            "values": {"denoise": 1.0},
            "label": "Denoise 0.55 → 1",
            "why": "Let the picture change more.",
            "note": "clamped",
        },
        {
            "values": {"sampler": "DPM++ 2M"},
            "label": "Sampler Euler a → DPM++ 2M",
            "why": "A sharper sampler.",
        },
    ]
    assert env.submitted == [], "an answer never queues"


def test_a_suggestion_the_form_does_not_allow_is_dropped_and_none_left_is_said(env):
    record = env.ask()
    env.acks_for(record)
    env.ai.advise(
        ("cfg", "very high", "Not a number."),
        ("sampler", "Heun", "Not in Forge's list."),
        ("seed", "keep", "Changes nothing."),
    )

    assert refused(env.acks_for(record)[0]) == (
        "action_unavailable",
        "assist_unavailable",
        "nothing_usable",
    )


def test_unknown_keys_are_dropped_and_words_are_scrubbed():
    words = vocabulary(
        {"settings": [{"key": "cfg", "label": "CFG", "kind": "number", "min": 1, "max": 15}]},
        {},
        {"cfg": 7},
        {},
    )
    advice = (
        SettingAdvice("bogus", "3", "Not a setting."),
        SettingAdvice("cfg", "12", "Line one\x07  and   more."),
    )

    found = advice_suggestions(words, advice, words.specs)

    assert found == [{"values": {"cfg": 12.0}, "label": "CFG 7 → 12", "why": "Line one and more."}]
    # A setting the form no longer has, at answer time, is dropped too.
    assert advice_suggestions(words, advice, {}) == []


def test_prompt_words_are_added_to_the_prompt_never_replacing_it(env):
    record = env.ask("rework_advice", "prompt_edit_rework")
    env.acks_for(record)
    [request] = env.ai.requests
    lines = dict(request.setting_lines)
    assert "mode" not in lines and "words to add at its end" in lines["positive"]
    env.ai.advise(("positive", "high contrast, deep shadows", "More contrast."))

    [ack] = env.acks_for(record)

    [suggestion] = ack["receipt"]["result"]["assist"]["suggestions"]
    assert suggestion["values"] == {
        "positive": "a red barn in a field, high contrast, deep shadows"
    }
    assert suggestion["label"] == 'Prompt: add "high contrast, deep shadows"'


def test_the_same_ask_again_gets_the_same_answer_without_asking_the_worker_again(env):
    first = env.ask(text="sharper")
    env.acks_for(first)
    env.ai.advise(("steps", "40", "More detail."))
    [answered] = env.acks_for(first)

    again = env.ask(text="sharper")
    [repeated] = env.acks_for(again)

    assert len(env.ai.requests) == 1
    assert repeated["receipt"]["result"] == answered["receipt"]["result"]


# -- when the AI cannot answer ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (OutcomeCode.NOT_INSTALLED, "not_set_up"),
        (OutcomeCode.UNAVAILABLE, "not_set_up"),
        (OutcomeCode.EGRESS_NOT_ATTESTED, "not_set_up"),
        (OutcomeCode.RESOURCE_INSUFFICIENT, "cannot_load"),
        (OutcomeCode.GENERATION_ACTIVE, "generating"),
    ],
)
def test_a_worker_that_cannot_run_is_answered_with_its_reason(env, code, reason):
    env.ai.refuse = code
    record = env.ask()

    assert refused(env.acks_for(record)[0]) == ("action_unavailable", "assist_unavailable", reason)
    assert env.submitted == []


def test_no_assist_service_is_answered_not_set_up(env):
    env.app.ai_assist = None
    record = env.ask()

    assert refused(env.acks_for(record)[0])[2] == "not_set_up"


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (OutcomeCode.YIELDED_TO_GENERATION, "generating"),
        (OutcomeCode.MALFORMED, "no_answer"),
        (OutcomeCode.REFUSED_BY_MODEL, "refused"),
        (OutcomeCode.TIMEOUT, "timed_out"),
    ],
)
def test_a_worker_that_ends_without_a_suggestion_is_answered_with_its_reason(env, code, reason):
    record = env.ask()
    env.acks_for(record)
    env.ai.fail(code)

    assert refused(env.acks_for(record)[0])[2] == reason


@pytest.mark.parametrize(
    ("code", "reason", "details"),
    [
        (OutcomeCode.UNAVAILABLE, "remote_health_timeout", {}),
        (OutcomeCode.UNAVAILABLE, "remote_response_lost", {}),
        # The worker was away, and the PC's own AI, which stands in, could not answer either.
        (OutcomeCode.GENERATION_ACTIVE, "generation_active", {"fallback": True}),
        (OutcomeCode.NOT_INSTALLED, "not_installed", {"fallback": True}),
    ],
)
def test_a_worker_that_is_away_is_not_called_not_set_up(env, code, reason, details):
    env.gateway.features = (*env.gateway.features, READY_FEATURE)
    record = env.ask()
    env.acks_for(record)
    env.ai.fail(code, reason, **details)

    assert refused(env.acks_for(record)[0])[2] == "worker_away"


@pytest.mark.parametrize(
    ("code", "reason", "details", "expected"),
    [
        (OutcomeCode.GENERATION_ACTIVE, "generation_active", {}, "generating"),
        (OutcomeCode.UNAVAILABLE, "service_closed", {}, "not_set_up"),
        # The PC's own AI did answer: what it said is what counts.
        (OutcomeCode.REFUSED_BY_MODEL, "refused", {"fallback": True}, "refused"),
    ],
)
def test_the_other_reasons_stay_as_they_were(env, code, reason, details, expected):
    env.gateway.features = (*env.gateway.features, READY_FEATURE)
    record = env.ask()
    env.acks_for(record)
    env.ai.fail(code, reason, **details)

    assert refused(env.acks_for(record)[0])[2] == expected


def test_a_gateway_without_the_new_reason_is_told_it_timed_out(env):
    assert READY_FEATURE == ASSIST_READY_FEATURE
    env.gateway.features = tuple(name for name in env.gateway.features if name != READY_FEATURE)
    record = env.ask()
    env.acks_for(record)
    env.ai.fail(OutcomeCode.UNAVAILABLE, "remote_health_timeout")

    assert refused(env.acks_for(record)[0])[2] == "timed_out"


def test_the_assist_section_is_one_closed_word_and_never_stops_the_sync():
    def app(readiness):
        return SimpleNamespace(ai_assist=SimpleNamespace(readiness=readiness))

    def broken():
        raise RuntimeError("a private path")

    for state in READINESS:
        assert assist.readiness(app(lambda state=state: state)) == state
    assert assist.readiness(app(broken)) == "off"
    assert assist.readiness(app(lambda: "C:/models")) == "off"
    assert assist.readiness(SimpleNamespace(ai_assist=None)) == "off"

    sources = AssistHandler().section_sources(ControlContext(app=app(lambda: "away")))
    [ready] = [source for source in sources if source.feature == READY_FEATURE]
    [section] = ready.build()
    assert (section.name, dict(section.body)) == ("assist", {"state": "away"})


def test_a_busy_worker_is_waited_for_then_answered_busy(env):
    env.ai.refuse = OutcomeCode.BUSY
    record = env.ask()

    assert env.acks_for(record) == []
    env.ticks.now += BUSY_SECONDS + 1

    assert refused(env.acks_for(record)[0])[2] == "busy"
    assert len(env.ai.requests) == 2


def test_a_worker_that_never_answers_is_cancelled_and_answered_timed_out(env):
    record = env.ask()
    env.acks_for(record)
    env.ticks.now += ANSWER_SECONDS + 1

    assert refused(env.acks_for(record)[0])[2] == "timed_out"
    assert env.ai.cancelled == [env.ai.requests[0].request_id]


# -- Suggest (a prompt rewrite) -------------------------------------------------------------------------------------


def test_suggest_rewrites_the_prompt_as_the_editors_own_keys(env):
    record = env.ask("prompt_rewrite", "prompt_edit", settings={"positive": "a red barn"})
    env.acks_for(record)
    [request] = env.ai.requests
    assert request.kind is SuggestionKind.PROMPT_REWRITE and request.positive_text == "a red barn"
    env.ai.rewrite("a weathered red barn in golden light")

    [ack] = env.acks_for(record)

    assert ack["receipt"]["action_summary"]["title"] == "Prompt suggestions"
    [suggestion] = ack["receipt"]["result"]["assist"]["suggestions"]
    assert suggestion == {
        "values": {"positive": "a weathered red barn in golden light"},
        "label": "Suggested prompt",
        "why": "A rewrite: more detail.",
    }


def test_a_rewrite_that_names_a_file_on_the_pc_is_not_offered(env):
    record = env.ask("prompt_rewrite", "prompt_edit")
    env.acks_for(record)
    env.ai.rewrite("a barn <lora:..\\secret:1>")

    assert refused(env.acks_for(record)[0])[2] == "nothing_usable"


# -- what is refused at once ------------------------------------------------------------------------------------------


def test_a_slot_proposal_is_about_a_pack_row_never_a_picture(env):
    record = env.ask("slot_proposal", "prompt_edit")

    assert refused(env.acks_for(record)[0])[:2] == ("action_unavailable", "control_unavailable")
    assert env.ai.requests == []


def test_a_form_the_pc_does_not_have_is_refused(env):
    record = env.ask("rework_advice", "no_such_form")

    assert refused(env.acks_for(record)[0])[:2] == ("action_unavailable", "choice_unavailable")


def test_words_that_name_a_file_are_refused(env):
    record = env.ask(text="use <lora:C:\\x:1>")

    assert refused(env.acks_for(record)[0])[:2] == ("action_unavailable", "setting_invalid")
    assert env.ai.requests == []


def test_the_registry_routes_assist_to_this_package():
    assert registry.CONTROLS["assist"] is assist.HANDLER
    assert isinstance(assist.HANDLER, AssistHandler)


def test_a_refusal_is_not_kept_so_asking_again_asks_the_ai_again(env):
    env.ai.refuse = OutcomeCode.GENERATION_ACTIVE
    first = env.ask()
    assert refused(env.acks_for(first)[0])[2] == "generating"

    env.ai.refuse = None
    again = env.ask()
    assert env.acks_for(again) == [], "asked again: the worker has it"
    assert len(env.ai.requests) == 2


def test_a_value_with_several_numbers_is_not_guessed():
    words = vocabulary(
        {"settings": [{"key": "cfg", "label": "CFG", "kind": "number", "min": 1, "max": 15}]},
        {},
        {"cfg": 7},
        {},
    )

    assert advice_suggestions(words, (SettingAdvice("cfg", "7 to 9", "More."),), words.specs) == []
