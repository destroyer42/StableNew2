"""MOTION-PROMPTS on the phone: ``assist`` with ``ask: motion_ideas`` and the ``motion_prompts`` section.

Hermetic: a fake AI Assist service answers when told; no model, GPU or network. The fake gateway checks every PC
payload against the schema, and admission must never be asked for anything.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistOutcome,
    AssistSuggestion,
    OutcomeCode,
    SuggestionKind,
)
from src.app.phone_control import motion_prompts
from src.app.phone_control.assist import AssistHandler
from src.app.phone_control.plan import ControlContext
from src.video.motion_intent import MOTION_PHRASE_MAX
from src.video.motion_prompt_ideas import (
    SOURCE_KEPT,
    SOURCE_SAVED,
    MotionIdea,
    MotionPromptSource,
)
from tests.app.test_phone_control_assist import AssistEnv, refused
from tests.helpers.review_gateway_fakes import validate_def
from tests.video.test_motion_prompt_ideas import FakeShelf


def ideas(env: AssistEnv, *phrases: str) -> None:
    request, on_done = env.ai.waiting.pop(0)
    suggestion = AssistSuggestion(
        SUGGESTION_SCHEMA_ID, SuggestionKind.MOTION_IDEAS, request.request_id, motion_ideas=phrases
    )
    on_done(
        AssistOutcome(
            OutcomeCode.SUGGESTION,
            request.request_id,
            suggestion=suggestion,
            details={"provider": "remote"},
        )
    )


@pytest.fixture
def env(tmp_path):
    environment = AssistEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def test_motion_ideas_for_a_picture_send_the_picture_and_answer_checked_motion_words(env):
    record = env.ask(ask="motion_ideas", target="make_video")

    assert env.acks_for(record) == [], "the record stays unanswered while the worker has it"
    [request] = env.ai.requests
    assert request.kind is SuggestionKind.MOTION_IDEAS
    assert request.image_jpeg.startswith(b"\xff\xd8")
    assert request.positive_text == "a red barn in a field"

    ideas(
        env, "the barn door swings open", "The barn door  swings open", "clouds drift over the roof"
    )
    [ack] = env.acks_for(record)

    assert ack["outcome"] == "applied"
    assert ack["receipt"]["action_summary"]["title"] == "Motion ideas"
    answer = ack["receipt"]["result"]["assist"]
    assert (answer["ask"], answer["for"], answer["by"]) == ("motion_ideas", "make_video", "remote")
    assert answer["suggestions"] == [
        {
            "values": {"motion": "the barn door swings open"},
            "label": "the barn door swings open",
            "why": "For this picture.",
        },
        {
            "values": {"motion": "clouds drift over the roof"},
            "label": "clouds drift over the roof",
            "why": "For this picture.",
        },
    ]
    assert env.submitted == [], "an answer never queues"


def test_motion_ideas_need_a_clip_form_and_say_why_the_ai_could_not_answer(env):
    wrong = env.ask(ask="motion_ideas", target="another_model")
    assert refused(env.acks_for(wrong)[0])[1] == "choice_unavailable"

    env.ai.refuse = OutcomeCode.UNAVAILABLE
    record = env.ask(ask="motion_ideas", target="rerun_clip")
    assert refused(env.acks_for(record)[0]) == (
        "action_unavailable",
        "assist_unavailable",
        "not_set_up",
    )


def test_an_answer_with_nothing_usable_is_said(env):
    record = env.ask(ask="motion_ideas", target="make_video")
    env.acks_for(record)
    request, on_done = env.ai.waiting.pop(0)
    on_done(AssistOutcome(OutcomeCode.MALFORMED, request.request_id, "fake"))
    assert refused(env.acks_for(record)[0])[2] == "no_answer"


def test_a_clip_is_asked_about_by_its_last_frame(monkeypatch, tmp_path):
    seen: list[str] = []
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not a real clip")
    monkeypatch.setattr(motion_prompts, "_clip_job", lambda context, path: "job-1")
    monkeypatch.setattr(motion_prompts, "_clip_prompt", lambda context, job_id: "a dog in a park")

    def frame(repository: Any, job_id: str) -> bytes:
        seen.append(job_id)
        return b"\xff\xd8" + b"1" * 8

    monkeypatch.setattr(motion_prompts, "clip_picture", frame)
    context = ControlContext(repository=object())
    request = motion_prompts.question(context, (clip, "0" * 64), "phone-abc")
    assert seen == ["job-1"] and request.positive_text == "a dog in a park"
    with pytest.raises(Exception) as refused_error:
        motion_prompts.question(ControlContext(), (clip, "0" * 64), "phone-abc")
    assert getattr(refused_error.value, "detail", "") == "video_unavailable"


def test_long_or_tagged_words_never_reach_the_form():
    request_id = "phone-x"
    suggestion = AssistSuggestion(
        SUGGESTION_SCHEMA_ID,
        SuggestionKind.MOTION_IDEAS,
        request_id,
        motion_ideas=("waves", "x" * (MOTION_PHRASE_MAX + 1)),
    )
    found = motion_prompts.suggestions(
        AssistOutcome(OutcomeCode.SUGGESTION, request_id, suggestion=suggestion),
        request_id,
        "continue_clip",
    )
    assert found == [
        {"values": {"motion": "waves"}, "label": "waves", "why": "For this clip's last frame."}
    ]


# -- MOTION-IDEAS-STYLE ---------------------------------------------------------------------------------------------


def _owner_source(monkeypatch, *saved: str) -> None:
    shelf = FakeShelf()
    for number, words in enumerate(saved):
        shelf.save(f"Saved {number}", "make_video", {"motion": words})
    source = MotionPromptSource(
        shelf=lambda: shelf, records_path=lambda: None, repository=lambda: None
    )
    monkeypatch.setattr("src.app.motion_prompts.source_for", lambda app: source)


def test_the_ask_carries_saved_phrases_and_a_full_length_idea_reaches_the_phone(env, monkeypatch):
    _owner_source(monkeypatch, "the kite dips and climbs")
    record = env.ask(ask="motion_ideas", target="make_video")
    env.acks_for(record)
    [request] = env.ai.requests
    assert request.example_phrases == ("the kite dips and climbs",)

    long = ("the camera drifts past the open barn door " * 30)[: MOTION_PHRASE_MAX - 1] + "."
    ideas(env, long)
    [ack] = env.acks_for(record)  # the fake gateway checks the ack against the sync schema

    [suggestion] = ack["receipt"]["result"]["assist"]["suggestions"]
    assert len(long) == MOTION_PHRASE_MAX and suggestion["values"] == {"motion": long}


def test_an_answer_of_only_owned_phrases_is_said_as_nothing_usable(env, monkeypatch):
    _owner_source(monkeypatch, "the kite dips and climbs")
    record = env.ask(ask="motion_ideas", target="make_video")
    env.acks_for(record)
    ideas(env)  # the validator dropped every idea as one the request already listed
    assert refused(env.acks_for(record)[0])[2] == "nothing_usable"


def test_a_source_that_fails_does_not_stop_the_ask(env, monkeypatch):
    def broken(app):
        raise OSError("no store")

    monkeypatch.setattr("src.app.motion_prompts.source_for", broken)
    record = env.ask(ask="motion_ideas", target="make_video")
    assert env.acks_for(record) == []
    [request] = env.ai.requests
    assert request.example_phrases == ()


# -- the section ----------------------------------------------------------------------------------------------------


class FakeSource:
    def __init__(
        self, saved: list[MotionIdea], kept: list[MotionIdea], can_save: bool = True
    ) -> None:
        self._saved, self._kept, self._can = saved, kept, can_save

    def saved(self) -> list[MotionIdea]:
        return list(self._saved)

    def kept(self) -> list[MotionIdea]:
        return list(self._kept)

    def can_save(self) -> bool:
        return self._can


def test_the_section_lists_saved_and_kept_motion_prompts_in_the_schema():
    source = FakeSource(
        [
            MotionIdea(
                "a small wave", SOURCE_SAVED, name="Little/wave", recipe_id="clip-1", revision=2
            )
        ],
        [MotionIdea("turns the head", SOURCE_KEPT, kept=2, tried=3, rating=4.25)],
    )
    section = motion_prompts.motion_prompts_section(source)  # type: ignore[arg-type]
    assert section.name == "motion_prompts" and not section.truncated
    assert section.body == {
        "can_save": True,
        "saved": [{"text": "a small wave", "name": "Little wave", "id": "clip-1", "revision": 2}],
        "kept": [{"text": "turns the head", "kept": 2, "tried": 3, "rating": 4.2}],
    }
    validate_def(dict(section.body), "section_body_motion_prompts")


def test_the_section_stays_within_its_bound():
    long = "y" * MOTION_PHRASE_MAX
    source = FakeSource(
        [
            MotionIdea(
                f"{n} {long}"[:MOTION_PHRASE_MAX],
                SOURCE_SAVED,
                name="n",
                recipe_id=f"clip-{n}",
                revision=1,
            )
            for n in range(50)
        ],
        [
            MotionIdea(f"{n} {long}"[:MOTION_PHRASE_MAX], SOURCE_KEPT, kept=1, tried=1)
            for n in range(30)
        ],
        can_save=False,
    )
    section = motion_prompts.motion_prompts_section(source)  # type: ignore[arg-type]
    validate_def(dict(section.body), "section_body_motion_prompts")
    from src.app.review_gateway_protocol import encode_json

    assert len(encode_json(dict(section.body))) <= motion_prompts.MAX_SECTION_BYTES


def test_the_assist_handler_publishes_the_section_only_with_an_app(monkeypatch):
    handler = AssistHandler()
    assert handler.section_sources(ControlContext()) == ()
    app = type("App", (), {})()
    source = FakeSource([], [], can_save=False)
    monkeypatch.setattr("src.app.motion_prompts.source_for", lambda found: source)
    published = handler.section_sources(ControlContext(app=app))[0]
    [section] = published.build()
    assert section.body == {"can_save": False, "saved": [], "kept": []}


def test_the_section_name_is_allowed_on_the_pc_and_the_gateway():
    from services.review_gateway.review_gateway import catalog_sections
    from src.app.review_gateway_protocol import SECTION_NAME

    assert SECTION_NAME.fullmatch("motion_prompts")
    assert catalog_sections.NAME.fullmatch("motion_prompts")
    script = (
        Path(__file__).resolve().parents[2]
        / "services/review_gateway/review_gateway/static/core/contract.js"
    ).read_text(encoding="utf-8")
    assert "|motion_prompts|" in script
