"""MOTION-PROMPTS: the shared motion-prompt source (saved, from kept clips, AI suggestions). Hermetic: no model, no Tk."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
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
from src.video import motion_prompt_ideas as ideas
from src.video.motion_intent import MOTION_PHRASE_MAX

JPEG = b"\xff\xd8" + b"0" * 16


@dataclass
class _Recipe:
    recipe_id: str
    revision: int
    name: str
    target: str
    values: dict[str, Any]
    provenance: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""


class FakeShelf:
    """The part of P5's ``VideoRecipeShelf`` the source uses."""

    def __init__(self) -> None:
        self.recipes: list[_Recipe] = []
        self.clock = 0

    def list_latest(self) -> list[_Recipe]:
        return list(self.recipes)

    def save(self, name, target, values, *, provenance=None, **_more):  # type: ignore[no-untyped-def]
        self.clock += 1
        recipe = _Recipe(
            f"clip-{self.clock:04d}",
            1,
            name,
            target,
            dict(values),
            dict(provenance or {}),
            f"2026-11-29T10:00:{self.clock:02d}",
        )
        self.recipes.append(recipe)
        return recipe


# -- saved ----------------------------------------------------------------------------------------------------------


def test_saved_lists_clip_recipes_with_motion_words_newest_first_once_each() -> None:
    shelf = FakeShelf()
    shelf.recipes = [
        _Recipe(
            "clip-a",
            1,
            "Little wave",
            "make_video",
            {"motion": "a small wave"},
            created_at="2026-11-01",
        ),
        _Recipe(
            "clip-b",
            2,
            "Length only",
            "make_video",
            {"duration_seconds": 3},
            created_at="2026-11-03",
        ),
        _Recipe(
            "clip-c", 1, "Again", "rerun_clip", {"motion": "A  small WAVE"}, created_at="2026-11-02"
        ),
        _Recipe(
            "clip-d",
            1,
            "Turn",
            "make_video",
            {"motion": "turns to the window"},
            created_at="2026-11-04",
        ),
    ]
    found = ideas.saved_ideas(shelf)
    assert [idea.text for idea in found] == ["turns to the window", "A small WAVE"]
    assert found[0].recipe_id == "clip-d" and found[0].source == ideas.SOURCE_SAVED
    assert found[1].detail == "Saved as Again"
    assert ideas.saved_ideas(None) == []


def test_a_star_saves_a_motion_only_clip_recipe_and_never_twice() -> None:
    shelf = FakeShelf()
    saved = ideas.save_motion_prompt(shelf, "  the camera  pans left ", surface="desktop")
    assert saved.text == "the camera pans left"
    (recipe,) = shelf.recipes
    assert recipe.target == ideas.SAVE_TARGET and recipe.values == {
        "motion": "the camera pans left"
    }
    assert recipe.provenance == {"surface": "desktop", "made_as": "motion_prompt"}
    again = ideas.save_motion_prompt(shelf, "The camera pans left", surface="phone")
    assert again.recipe_id == saved.recipe_id and len(shelf.recipes) == 1


@pytest.mark.parametrize("text", ["", "   ", "x" * (MOTION_PHRASE_MAX + 1), "a\x00b", 7])
def test_unusable_words_are_refused(text: Any) -> None:
    with pytest.raises(ideas.MotionIdeaError):
        ideas.save_motion_prompt(FakeShelf(), text, surface="desktop")


def test_without_the_recipe_store_saving_says_so() -> None:
    with pytest.raises(ideas.MotionIdeaError, match="recipe store"):
        ideas.save_motion_prompt(None, "a small wave", surface="desktop")


def test_a_long_phrase_gets_a_short_name() -> None:
    name = ideas.recipe_name(
        "walks slowly along the river bank while the wind moves the tall grass around"
    )
    assert len(name) <= ideas.NAME_MAX and name.endswith("…")


# -- from kept clips ------------------------------------------------------------------------------------------------


def _decision(digest: str, path: str, disposition: str, at: str, job: str = "") -> dict[str, Any]:
    return {
        "timestamp": at,
        "metadata": {
            "record_kind": "review_disposition",
            "artifact_sha256": digest,
            "image_path": path,
            "review_disposition": disposition,
            "decided_at": at,
            **({"source_job_id": job} if job else {}),
        },
    }


def _score(digest: str, path: str, rating: int, at: str) -> dict[str, Any]:
    return {
        "timestamp": at,
        "metadata": {
            "record_kind": "review_tab_feedback",
            "artifact_sha256": digest,
            "image_path": path,
            "user_rating_raw": rating,
        },
    }


def _clip_review(digest: str, path: str, rating: int, at: str, job: str) -> dict[str, Any]:
    return {
        "timestamp": at,
        "metadata": {
            "record_kind": "video_workflow_quality_rating",
            "video_quality_review": {
                "entry_type": "clip_review",
                "job_id": job,
                "artifact": {"path": path, "sha256": digest},
                "overall_rating": rating,
                "reviewed_at": at,
            },
        },
    }


def test_verdicts_keep_the_latest_decision_and_rating_of_clips_only() -> None:
    rows = [
        _decision("aa", "out/a.mp4", "discard", "2026-11-01"),
        _decision("aa", "out/a.mp4", "retain", "2026-11-02"),
        _decision("bb", "out/b.png", "retain", "2026-11-02"),  # a picture
        _score("cc", "out/c.mp4", 2, "2026-11-03"),
        _decision("cc", "out/c.mp4", "retain", "2026-11-01"),
        _decision("dd", "out/d.mp4", "cleared", "2026-11-04"),
        _clip_review("ee", "out/e.webm", 5, "2026-11-05", "job-e"),
        {"metadata": "not an object"},
    ]
    found = {verdict.digest: verdict for verdict in ideas.clip_verdicts(rows)}
    assert set(found) == {"aa", "cc", "dd", "ee"}
    assert found["aa"].worked is True and found["aa"].at == "2026-11-02"
    assert found["cc"].worked is False  # the rating wins over the keep
    assert found["dd"].worked is None
    assert found["ee"].worked is True and found["ee"].job_id == "job-e"


def _verdict(
    digest: str, *, keep: str = "", rating: float | None = None, at: str = ""
) -> ideas.ClipVerdict:
    return ideas.ClipVerdict(digest, f"out/{digest}.mp4", disposition=keep, rating=rating, at=at)


def test_ranking_counts_what_worked_then_how_often_then_newest() -> None:
    clips = [
        ("a gentle breeze", _verdict("1", keep="retain", at="2026-11-01")),
        ("A gentle breeze", _verdict("2", keep="retain", at="2026-11-03")),
        ("a gentle breeze", _verdict("3", keep="discard", at="2026-11-02")),
        ("turns the head", _verdict("4", rating=5, at="2026-11-04")),
        ("turns the head", _verdict("5", rating=4, at="2026-11-02")),
        ("jumps", _verdict("6", keep="retain", at="2026-11-09")),
        ("never kept", _verdict("7", keep="discard", at="2026-11-09")),
        ("", _verdict("8", keep="retain", at="2026-11-09")),
    ]
    ranked = ideas.rank(clips)
    assert [idea.text for idea in ranked] == ["turns the head", "A gentle breeze", "jumps"]
    head = ranked[0]
    assert (head.kept, head.tried, head.rating) == (2, 2, 4.5)
    assert head.detail == "Worked in 2 of 2 clips · rated 4.5"
    assert ranked[1].detail == "Worked in 2 of 3 clips"


def _snapshot(phrase: str) -> dict[str, Any]:
    return {
        "normalized_job": {
            "job_id": "x",
            "extra_metadata": {"video_workflow": {"motion_intent": {"motion_phrase": phrase}}},
        }
    }


def test_the_source_resolves_each_clip_once_and_caches_until_the_evidence_changes(
    tmp_path: Path,
) -> None:
    records = tmp_path / "learning_records.jsonl"
    rows = [
        _decision("aa", "out/a.mp4", "retain", "2026-11-01"),
        _decision("bb", "out/b.mp4", "retain", "2026-11-02", job="job-b"),
    ]
    records.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    resolved: list[str] = []
    read: list[list[str]] = []

    def resolve(_repository: Any, path: str) -> str:
        resolved.append(path)
        return "job-a"

    phrases = {"job-a": "waves hello", "job-b": "waves hello"}

    def snapshots(job_ids):  # type: ignore[no-untyped-def]
        read.append(list(job_ids))
        return {job_id: {"phrase": phrases[job_id]} for job_id in job_ids}

    source = ideas.MotionPromptSource(
        shelf=lambda: None,
        records_path=lambda: records,
        repository=lambda: object(),
        snapshots=snapshots,
        resolve_job=resolve,
    )
    original = ideas.phrase_of_snapshot
    ideas.phrase_of_snapshot = lambda snapshot: snapshot["phrase"]  # type: ignore[assignment]
    try:
        first = source.kept()
        assert [(idea.text, idea.kept) for idea in first] == [("waves hello", 2)]
        assert resolved == ["out/a.mp4"]  # the recorded job id is used where there is one
        assert source.kept() == first and len(read) == 1
        with records.open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(_decision("cc", "out/c.mp4", "discard", "2026-11-03", job="job-b"))
                + "\n"
            )
        again = source.kept()
        assert again[0].tried == 3 and resolved == ["out/a.mp4"] and len(read) == 1
    finally:
        ideas.phrase_of_snapshot = original  # type: ignore[assignment]
    assert source.saved() == [] and not source.can_save()


def test_a_snapshot_without_a_phrase_gives_nothing() -> None:
    assert ideas.phrase_of_snapshot({}) == ""
    assert ideas.phrase_of_snapshot({"normalized_job": "bad"}) == ""


def test_a_kept_clip_of_a_real_job_lists_its_recorded_phrase(tmp_path: Path) -> None:
    """The production path: a Video Workflow NJR with motion intent, a real SQLite repository, the clip resolved by
    its file and the phrase read from the frozen snapshot."""

    from src.queue.job_model import JobStatus
    from src.video.motion_intent import MOTION_INTENT_FIELD, motion_intent_record
    from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app, make_image
    from tests.helpers.video_review_211 import finish, new_repository, persist

    _app, controller, service = make_app(tmp_path)
    form = controller.build_default_form_state()
    form.update(workflow_id=RECOMMENDED_ID, prompt="a dog in a park", seed="7", frame_count=49)
    form[MOTION_INTENT_FIELD] = motion_intent_record(
        intent="animate",
        preset=None,
        preset_modified=False,
        motion_phrase="wags its tail",
        duration=None,
        basis={},
    )
    controller.submit_video_workflow_job(
        source_image_path=make_image(tmp_path / "source.png"), form_data=dict(form)
    )
    repository = new_repository(tmp_path)
    [job_id] = persist(repository, [service.submitted[-1]])
    clip = tmp_path / "output" / f"{job_id}_clip.mp4"
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(b"not decoded here")
    finish(
        repository,
        job_id,
        JobStatus.COMPLETED,
        result={"metadata": {"video_workflow_artifact": {"primary_path": str(clip)}}},
    )
    records = tmp_path / "learning_records.jsonl"
    records.write_text(
        json.dumps(_decision("ab" * 32, str(clip), "retain", "2026-11-29")) + "\n", encoding="utf-8"
    )
    source = ideas.MotionPromptSource(
        shelf=lambda: None, records_path=lambda: records, repository=lambda: repository
    )
    [idea] = source.kept()
    assert (idea.text, idea.kept, idea.tried) == ("wags its tail", 1, 1)


# -- suggested ------------------------------------------------------------------------------------------------------


def test_a_suggestion_request_carries_the_picture_and_the_answer_is_checked_again() -> None:
    request = ideas.ideas_request("motion-ideas-1", "a dog in a park", JPEG)
    assert request.kind is SuggestionKind.MOTION_IDEAS and request.image_jpeg == JPEG
    suggestion = AssistSuggestion(
        SUGGESTION_SCHEMA_ID,
        SuggestionKind.MOTION_IDEAS,
        "motion-ideas-1",
        motion_ideas=("runs after a ball", "Runs after  a ball", "x" * (MOTION_PHRASE_MAX + 5)),
    )
    found = ideas.suggested_ideas(
        AssistOutcome(OutcomeCode.SUGGESTION, "motion-ideas-1", suggestion=suggestion),
        "motion-ideas-1",
    )
    assert [idea.text for idea in found] == ["runs after a ball"]
    assert (
        ideas.suggested_ideas(
            AssistOutcome(OutcomeCode.SUGGESTION, "motion-ideas-1", suggestion=suggestion),
            "another",
        )
        == []
    )
    assert (
        ideas.suggested_ideas(AssistOutcome(OutcomeCode.BUSY, "motion-ideas-1"), "motion-ideas-1")
        == []
    )


# -- P5's real store ------------------------------------------------------------------------------------------------


def test_a_star_is_a_real_p5_clip_recipe_listed_by_the_recipes_section(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from src.app.motion_prompts import recipe_shelf
    from src.app.phone_control.sections_recipes import recipes_section
    from src.generation_profiles.identity import ModelIdentityResolver
    from src.generation_profiles.service import GenerationProfileService
    from src.generation_profiles.store import GenerationProfileStore

    service = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    app = SimpleNamespace(generation_profiles=SimpleNamespace(service=service))
    shelf = recipe_shelf(app)
    assert shelf is not None

    saved = ideas.save_motion_prompt(shelf, "the camera pans left", surface="desktop")
    files = list((tmp_path / "profiles").rglob("r0001.json"))
    assert len(files) == 1 and files[0].parent.parent.name == "video"
    assert json.loads(files[0].read_text(encoding="utf-8"))["values"] == {
        "motion": "the camera pans left"
    }
    assert [idea.text for idea in ideas.saved_ideas(shelf)] == ["the camera pans left"]
    assert (
        ideas.save_motion_prompt(shelf, "The camera pans left", surface="phone").recipe_id
        == saved.recipe_id
    )

    [entry] = recipes_section(service).body["recipes"]
    assert (entry["kind"], entry["target"], entry["source"]) == ("clip", "make_video", "desktop")
    assert entry["values"] == {"motion": "the camera pans left"}


# -- style examples (MOTION-IDEAS-STYLE) ----------------------------------------------------------------------------


def test_style_examples_keep_their_order_once_each_and_within_the_bounds() -> None:
    offered = [
        ideas.MotionIdea(text, ideas.SOURCE_SAVED)
        for text in (
            "a small  wave",
            "A small wave",
            "a <lora:x:1> wave",
            "the camera [slowly] pans",
            "y" * 301,
            "turns to the window",
        )
    ]
    assert ideas.style_examples(offered) == ("a small wave", "turns to the window")
    many = [ideas.MotionIdea(f"phrase {n}", ideas.SOURCE_KEPT) for n in range(9)]
    assert ideas.style_examples(many) == tuple(f"phrase {n}" for n in range(6))
    long = [ideas.MotionIdea(f"{n} " + "z" * 298, ideas.SOURCE_SAVED) for n in range(6)]
    short = ideas.MotionIdea("no room left", ideas.SOURCE_KEPT)
    assert ideas.style_examples([*long, short]) == tuple(idea.text for idea in long[:5])


def test_examples_are_saved_then_kept_and_a_list_that_fails_is_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = ideas.MotionPromptSource(
        shelf=lambda: None, records_path=lambda: None, repository=lambda: None
    )
    saved = [ideas.MotionIdea("a small wave", ideas.SOURCE_SAVED)]
    kept = [ideas.MotionIdea("turns to the window", ideas.SOURCE_KEPT)]

    def broken() -> list[ideas.MotionIdea]:
        raise OSError("unreadable")

    monkeypatch.setattr(source, "saved", lambda: saved)
    monkeypatch.setattr(source, "kept", lambda: kept)
    assert source.examples() == ("a small wave", "turns to the window")
    monkeypatch.setattr(source, "saved", broken)
    assert source.examples() == ("turns to the window",)
    monkeypatch.setattr(source, "kept", broken)
    assert source.examples() == ()


def test_a_request_carries_its_examples() -> None:
    assert ideas.ideas_request("i1", "a dog", JPEG).example_phrases == ()
    request = ideas.ideas_request("i1", "a dog", JPEG, ("a small wave",))
    assert request.example_phrases == ("a small wave",)
