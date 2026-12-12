"""Motion prompts to pick from: one shared list for the desktop Video Workflow tab and the phone (MOTION-PROMPTS).

Three sources, all read-only except an explicit save, and none of them queues anything:

* **Saved**: motion words the operator kept. There is no store of its own: a saved motion prompt is a clip recipe
  (``generation_profiles.video_recipes``, PHONE-CONTROL P5, written through the clip recipe library of RECIPES-3
  RC-0) holding only ``motion``, and every clip recipe that has
  motion words is listed too, in the library's order (RC-3). A star saves one.
* **From kept clips**: the motion phrases of clips the operator kept or rated 4 or 5, ranked by how often they worked
  (:func:`rank`). Decisions and ratings come from the Learning evidence file; a clip's phrase comes from its job's
  frozen NJR (``video_workflow.motion_intent.motion_phrase``), so a clip made before motion intent was recorded has
  none.
* **Suggested**: 1 to 3 phrases the AI Assist service writes for one picture (``SuggestionKind.MOTION_IDEAS``), from
  the source picture or a clip's last frame. Built here as a request; the caller submits it on its own thread.
  A few saved and kept phrases go with it as style examples (:func:`style_examples`).

Blocking work (reading the evidence file, resolving clip files to jobs, decoding a last frame) runs on the caller's
worker, never on Tk.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.ai_assist.contracts import (
    MAX_IDEA_EXAMPLE_CHARS,
    MAX_IDEA_EXAMPLES,
    MAX_IDEA_EXAMPLES_CHARS,
    MAX_MOTION_IDEAS,
    MAX_TEXT_CHARS,
    AssistOutcome,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)
from src.ai_assist.image import prepare_image
from src.video.motion_intent import MOTION_PHRASE_MAX

log = logging.getLogger(__name__)

SOURCE_SAVED = "saved"
SOURCE_SUGGESTED = "suggested"
SOURCE_KEPT = "kept"
MAX_SAVED = 50
MAX_KEPT = 30
#: A clip "worked" when it was rated 4 or 5, or kept and not rated; it "missed" when rated 1 or 2, or deleted and not
#: rated. A 3 counts as tried only.
WORKED_RATING = 4
MISSED_RATING = 2
#: Where a saved motion prompt is filed among the clip recipes (a Make clip recipe holding only the motion words).
SAVE_TARGET = "make_video"
NAME_MAX = 60
_VIDEO_SUFFIXES = (".mp4", ".webm", ".mov", ".gif")
_DISPOSITION_KIND = "review_disposition"
_SCORE_KIND = "review_tab_feedback"
_CLIP_REVIEW_KIND = "video_workflow_quality_rating"


class MotionIdeaError(ValueError):
    """A motion prompt that cannot be saved: empty, too long, or not one plain line."""


@dataclass(frozen=True)
class MotionIdea:
    """One option. ``text`` is what fills the Motion field; the rest says where it came from."""

    text: str
    source: str
    #: Saved: the recipe's name, id and revision.
    name: str = ""
    recipe_id: str = ""
    revision: int = 0
    #: From kept clips: clips with it that worked, clips with it that were decided or rated, their mean 1-5 rating.
    kept: int = 0
    tried: int = 0
    rating: float | None = None
    last_seen: str = ""

    @property
    def detail(self) -> str:
        if self.source == SOURCE_SAVED:
            return f"Saved as {self.name}" if self.name and self.name != self.text else "Saved"
        if self.source == SOURCE_KEPT:
            clips = "clip" if self.tried == 1 else "clips"
            line = f"Worked in {self.kept} of {self.tried} {clips}"
            return f"{line} · rated {self.rating:.1f}" if self.rating is not None else line
        return "Suggested by the AI for this picture"


def phrase_key(text: str) -> str:
    """Two phrases that differ only in spacing or case are the same option."""

    return " ".join(str(text).split()).casefold()


def clean_phrase(text: Any) -> str:
    """One plain line of motion words, or :class:`MotionIdeaError`."""

    if not isinstance(text, str):
        raise MotionIdeaError("Motion words must be text.")
    if any(ord(char) < 32 and char not in "\t\n\r" for char in text):
        raise MotionIdeaError("Motion words cannot hold control characters.")
    words = " ".join(text.split())
    if not words:
        raise MotionIdeaError("There are no motion words to save.")
    if len(words) > MOTION_PHRASE_MAX:
        raise MotionIdeaError(f"Motion words are at most {MOTION_PHRASE_MAX} characters.")
    return words


def recipe_name(text: str) -> str:
    """A recipe name for saved motion words: the words themselves, cut at a word near 60 characters."""

    words = " ".join(text.replace("/", " ").replace("\\", " ").split())
    if len(words) <= NAME_MAX:
        return words
    cut = words[: NAME_MAX - 1].rsplit(" ", 1)[0] or words[: NAME_MAX - 1]
    return cut.rstrip(" ,.;") + "…"


# -- saved --------------------------------------------------------------------------------------------------------


def _motion_of(recipe: Any) -> str:
    values = getattr(recipe, "values", None)
    found = values.get("motion") if isinstance(values, Mapping) else None
    try:
        return clean_phrase(found) if isinstance(found, str) and found.strip() else ""
    except MotionIdeaError:
        return ""


def _library_order(shelf: Any) -> list[Any] | None:
    """The recipes in the owner's library order (``ClipRecipeLibrary.snapshot``), or ``None`` for a shelf with none."""

    snapshot = getattr(shelf, "snapshot", None)
    if not callable(snapshot):
        return None
    return list(snapshot().entries)


def saved_ideas(shelf: Any) -> list[MotionIdea]:
    """Every clip recipe with motion words, one per phrase, at most :data:`MAX_SAVED`.

    RC-3: in the order of the recipe library (the owner's order in Create > Recipes, never-ordered recipes first and
    newest first), so reordering a recipe there reorders it here and on the phone. A shelf without a library keeps the
    newest-first reading it always had."""

    if shelf is None:
        return []
    recipes = _library_order(shelf)
    if recipes is None:
        recipes = sorted(
            shelf.list_latest(),
            key=lambda recipe: (
                str(getattr(recipe, "created_at", "")),
                getattr(recipe, "recipe_id", ""),
            ),
            reverse=True,
        )
    found: list[MotionIdea] = []
    seen: set[str] = set()
    for recipe in recipes:
        text = _motion_of(recipe)
        key = phrase_key(text)
        if not text or key in seen:
            continue
        seen.add(key)
        found.append(
            MotionIdea(
                text,
                SOURCE_SAVED,
                name=str(getattr(recipe, "name", "")),
                recipe_id=str(getattr(recipe, "recipe_id", "")),
                revision=int(getattr(recipe, "revision", 0) or 0),
            )
        )
        if len(found) >= MAX_SAVED:
            break
    return found


def save_motion_prompt(shelf: Any, text: Any, *, surface: str, name: str = "") -> MotionIdea:
    """Save motion words as a clip recipe (P5's store, through the library); words already saved are not saved twice.

    ``shelf`` is the clip recipe library, or anything with ``list_latest()`` and ``save(name, target, values,
    provenance=...)``.
    """

    if shelf is None:
        raise MotionIdeaError(
            "Saving motion prompts needs the recipe store, which this StableNew does not have yet."
        )
    words = clean_phrase(text)
    for idea in saved_ideas(shelf):
        if phrase_key(idea.text) == phrase_key(words):
            return idea
    recipe = shelf.save(
        name.strip()[:NAME_MAX] or recipe_name(words),
        SAVE_TARGET,
        {"motion": words},
        provenance={"surface": surface, "made_as": "motion_prompt"},
    )
    return MotionIdea(
        words,
        SOURCE_SAVED,
        name=str(recipe.name),
        recipe_id=str(recipe.recipe_id),
        revision=int(recipe.revision),
    )


# -- from kept clips ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ClipVerdict:
    """What the operator last said about one clip (by its bytes)."""

    digest: str
    path: str
    job_id: str = ""
    disposition: str = ""
    rating: float | None = None
    at: str = ""

    @property
    def worked(self) -> bool | None:
        """True, False, or None for a 3 or a decision that counts neither way."""

        if self.rating is not None:
            if self.rating >= WORKED_RATING:
                return True
            if self.rating <= MISSED_RATING:
                return False
            return None
        if self.disposition == "retain":
            return True
        if self.disposition == "discard":
            return False
        return None


def _rating(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 1 <= value <= 5 else None


def clip_verdicts(rows: Iterable[Mapping[str, Any]]) -> list[ClipVerdict]:
    """The latest decision and the latest 1-5 rating of each clip, from evidence rows in append order. Pure."""

    decided: dict[str, tuple[str, str, str]] = {}  # digest -> (disposition, time, path)
    rated: dict[str, tuple[float, str, str]] = {}  # digest -> (rating, time, path)
    paths: dict[str, str] = {}
    jobs: dict[str, str] = {}
    for row in rows:
        metadata = row.get("metadata") if isinstance(row, Mapping) else None
        if not isinstance(metadata, Mapping):
            continue
        kind = metadata.get("record_kind")
        when = str(row.get("timestamp") or "")
        if kind in (_DISPOSITION_KIND, _SCORE_KIND):
            digest = str(metadata.get("artifact_sha256") or "").strip().lower()
            path = str(metadata.get("image_path") or "")
            job_id = str(metadata.get("source_job_id") or "").strip()
            if kind == _DISPOSITION_KIND:
                if digest:
                    when = str(metadata.get("decided_at") or when)
                    decided[digest] = (str(metadata.get("review_disposition") or ""), when, path)
            elif digest and (score := _rating(metadata.get("user_rating_raw"))) is not None:
                rated[digest] = (score, when, path)
        elif kind == _CLIP_REVIEW_KIND:
            payload = metadata.get("video_quality_review")
            if not isinstance(payload, Mapping) or payload.get("entry_type") != "clip_review":
                continue
            artifact = payload.get("artifact")
            artifact = artifact if isinstance(artifact, Mapping) else {}
            digest = str(artifact.get("sha256") or "").strip().lower()
            path = str(artifact.get("path") or "")
            job_id = str(payload.get("job_id") or "").strip()
            score = _rating(payload.get("overall_rating"))
            if digest and score is not None:
                rated[digest] = (score, str(payload.get("reviewed_at") or when), path)
        else:
            continue
        if digest and path:
            paths[digest] = path
        if digest and job_id:
            jobs[digest] = job_id
    found: list[ClipVerdict] = []
    for digest in dict.fromkeys([*decided, *rated]):
        path = paths.get(digest, "")
        if not path.lower().endswith(_VIDEO_SUFFIXES):
            continue
        disposition, decided_at, _ = decided.get(digest, ("", "", ""))
        if disposition in ("cleared", "hold"):  # neither is a verdict
            disposition = ""
        score, rated_at, _ = rated.get(digest, (None, "", ""))
        found.append(
            ClipVerdict(
                digest,
                path,
                job_id=jobs.get(digest, ""),
                disposition=disposition,
                rating=score,
                at=max(decided_at, rated_at),
            )
        )
    return found


def read_clip_verdicts(records_path: str | os.PathLike[str] | None) -> list[ClipVerdict]:
    """The clip verdicts in the evidence file (read-only; a bad line is skipped; no file means none)."""

    path = Path(records_path) if records_path else None
    if path is None or not path.is_file():
        return []

    def rows() -> Iterable[Mapping[str, Any]]:
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if not any(
                    kind in line for kind in (_DISPOSITION_KIND, _SCORE_KIND, _CLIP_REVIEW_KIND)
                ):
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, Mapping):
                    yield row

    return clip_verdicts(rows())


def phrase_of_snapshot(snapshot: Mapping[str, Any]) -> str:
    """The motion phrase a clip job recorded (``video_workflow.motion_intent``), or ``""``."""

    from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot

    try:
        record = normalized_job_from_snapshot(snapshot)
    except Exception as error:  # noqa: BLE001 - an old or damaged snapshot has no phrase to offer
        log.debug("A clip's job snapshot could not be read (%s)", type(error).__name__)
        return ""
    metadata = getattr(record, "extra_metadata", None) if record is not None else None
    video = metadata.get("video_workflow") if isinstance(metadata, Mapping) else None
    intent = video.get("motion_intent") if isinstance(video, Mapping) else None
    phrase = intent.get("motion_phrase") if isinstance(intent, Mapping) else None
    try:
        return clean_phrase(phrase) if isinstance(phrase, str) and phrase.strip() else ""
    except MotionIdeaError:
        return ""


def rank(clips: Iterable[tuple[str, ClipVerdict]]) -> list[MotionIdea]:
    """Phrases of clips that worked, best first. Pure.

    The rule: a phrase is listed when at least one clip with it worked. Order by the number of clips with it that
    worked, then by how often it worked when it was tried (``(worked + 1) / (tried + 2)``, so one keep in one try does
    not beat three in four), then by the newest verdict. At most :data:`MAX_KEPT`.
    """

    groups: dict[str, dict[str, Any]] = {}
    for phrase, verdict in clips:
        outcome = verdict.worked
        if not phrase:
            continue
        group = groups.setdefault(
            phrase_key(phrase),
            {"text": phrase, "worked": 0, "tried": 0, "ratings": [], "last": "", "text_at": ""},
        )
        group["tried"] += 1
        if outcome is True:
            group["worked"] += 1
            if verdict.at >= group["text_at"]:
                group["text"], group["text_at"] = (
                    phrase,
                    verdict.at,
                )  # the newest wording that worked
        if verdict.rating is not None:
            group["ratings"].append(verdict.rating)
        group["last"] = max(group["last"], verdict.at)
    listed = [group for group in groups.values() if group["worked"] > 0]
    listed.sort(
        key=lambda group: (
            group["worked"],
            (group["worked"] + 1) / (group["tried"] + 2),
            group["last"],
        ),
        reverse=True,
    )
    return [
        MotionIdea(
            group["text"],
            SOURCE_KEPT,
            kept=group["worked"],
            tried=group["tried"],
            rating=(sum(group["ratings"]) / len(group["ratings"])) if group["ratings"] else None,
            last_seen=group["last"],
        )
        for group in listed[:MAX_KEPT]
    ]


# -- suggested ----------------------------------------------------------------------------------------------------


def style_examples(ideas: Iterable[MotionIdea]) -> tuple[str, ...]:
    """The phrases sent with an ideas request as examples: in the given order, each once, within the bounds.

    A phrase with an angle or square bracket is left out (no idea may hold one), and so is one that does not fit."""

    found: list[str] = []
    seen: set[str] = set()
    room = MAX_IDEA_EXAMPLES_CHARS
    for idea in ideas:
        try:
            words = clean_phrase(idea.text)
        except MotionIdeaError:
            continue
        if (
            phrase_key(words) in seen
            or any(char in words for char in "<>[]")
            or len(words) > min(room, MAX_IDEA_EXAMPLE_CHARS)
        ):
            continue
        seen.add(phrase_key(words))
        found.append(words)
        room -= len(words)
        if len(found) == MAX_IDEA_EXAMPLES:
            break
    return tuple(found)


def ideas_request(
    request_id: str, prompt: str, picture_jpeg: bytes, examples: tuple[str, ...] = ()
) -> AssistRequest:
    """The AI Assist request for a few motion phrases for one picture. ``ValueError`` when it cannot be asked."""

    return AssistRequest(
        request_id,
        SuggestionKind.MOTION_IDEAS,
        positive_text=" ".join(str(prompt).split())[:MAX_TEXT_CHARS],
        content_class="sensitive",
        image_jpeg=picture_jpeg,
        example_phrases=examples,
    )


def suggested_ideas(outcome: AssistOutcome, request_id: str) -> list[MotionIdea]:
    """The phrases of an answer to :func:`ideas_request`, checked again; empty for anything else."""

    suggestion = outcome.suggestion
    if (
        outcome.code is not OutcomeCode.SUGGESTION
        or suggestion is None
        or outcome.request_id != request_id
        or suggestion.request_id != request_id
        or suggestion.kind is not SuggestionKind.MOTION_IDEAS
    ):
        return []
    found: list[MotionIdea] = []
    seen: set[str] = set()
    for text in suggestion.motion_ideas[:MAX_MOTION_IDEAS]:
        try:
            words = clean_phrase(text)
        except MotionIdeaError:
            continue
        if phrase_key(words) not in seen:
            seen.add(phrase_key(words))
            found.append(MotionIdea(words, SOURCE_SUGGESTED))
    return found


def picture_of(path: str | os.PathLike[str]) -> bytes:
    """The reduced JPEG of a picture for the AI. ``OSError`` or ``ValueError`` when it cannot be read."""

    return prepare_image(Path(path))


def clip_picture(repository: Any, job_id: str) -> bytes:
    """The reduced JPEG of a clip's last frame (a recorded frame, else decoded into a temporary folder that is
    removed). ``OSError`` or ``ValueError`` when there is none."""

    from src.video.storyboard_root import StoryboardRootError, clip_last_frame

    with tempfile.TemporaryDirectory(prefix="stablenew-motion-") as scratch:
        try:
            frame = clip_last_frame(repository, job_id, scratch)
        except StoryboardRootError as error:
            raise ValueError(str(error)) from error
        return prepare_image(frame)


# -- the shared source --------------------------------------------------------------------------------------------


def _default_snapshots(
    repository: Any,
) -> Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]]:
    def read(job_ids: Sequence[str]) -> Mapping[str, Mapping[str, Any]]:
        from src.queue.job_repository import JobRepository

        path = getattr(repository, "path", None)
        if path is None or not Path(path).is_file():
            return {}
        return JobRepository.read_snapshots_for_jobs(path, job_ids)

    return read


def _resolved_job(repository: Any, path: str) -> str:
    from src.video.storyboard_import import resolve_published_clip

    known = resolve_published_clip(path, repository=repository)
    return str(known.job_id or "")


class MotionPromptSource:
    """Saved and kept-clip motion prompts for one app. Thread-safe; :meth:`kept` and :meth:`save` block.

    ``shelf`` returns P5's clip recipe shelf (``None`` before it exists); ``records_path`` the Learning evidence file;
    ``repository`` the job repository. The kept-clip list is rebuilt only when the evidence file changes, and a clip's
    job is resolved once per run of the app.
    """

    def __init__(
        self,
        *,
        shelf: Callable[[], Any],
        records_path: Callable[[], str | os.PathLike[str] | None],
        repository: Callable[[], Any],
        snapshots: Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]] | None = None,
        resolve_job: Callable[[Any, str], str] = _resolved_job,
    ) -> None:
        self._shelf = shelf
        self._records_path = records_path
        self._repository = repository
        self._snapshots = snapshots
        self._resolve_job = resolve_job
        self._lock = threading.Lock()  # the kept-clip cache
        self._save_lock = (
            threading.Lock()
        )  # one save at a time, so the same words are not saved twice
        self._kept: tuple[tuple[int, int, str], list[MotionIdea]] | None = None
        self._jobs: dict[str, str] = {}
        self._phrases: dict[str, str] = {}

    def shelf(self) -> Any:
        try:
            return self._shelf()
        except Exception as error:  # noqa: BLE001 - no recipe store: nothing saved, and saving says why
            log.debug("The clip recipe shelf is not available (%s)", type(error).__name__)
            return None

    def can_save(self) -> bool:
        return self.shelf() is not None

    def saved(self) -> list[MotionIdea]:
        return saved_ideas(self.shelf())

    def examples(self) -> tuple[str, ...]:
        """Style examples for an ideas request: saved phrases first, then kept ones by rank. A list that cannot
        be read gives none, so it never stops an ask."""

        ideas: list[MotionIdea] = []
        for read in (self.saved, self.kept):
            try:
                ideas += read()
            except Exception as error:  # noqa: BLE001 - ask without these examples
                log.debug("No example phrases from one list (%s)", type(error).__name__)
        return style_examples(ideas)

    def save(self, text: Any, *, surface: str, name: str = "") -> MotionIdea:
        with self._save_lock:
            return save_motion_prompt(self.shelf(), text, surface=surface, name=name)

    def kept(self) -> list[MotionIdea]:
        path = self._records_path()
        if not path or not Path(path).is_file():
            return []
        stat = Path(path).stat()
        stamp = (stat.st_mtime_ns, stat.st_size, str(path))
        with self._lock:
            if self._kept is not None and self._kept[0] == stamp:
                return list(self._kept[1])
            found = self._build_kept(path)
            self._kept = (stamp, found)
            return list(found)

    def _build_kept(self, path: str | os.PathLike[str]) -> list[MotionIdea]:
        verdicts = [verdict for verdict in read_clip_verdicts(path) if verdict.worked is not None]
        repository = self._repository()
        for verdict in verdicts:
            if verdict.digest in self._jobs:
                continue
            job_id = verdict.job_id
            if not job_id and repository is not None:
                try:
                    job_id = self._resolve_job(repository, verdict.path)
                except Exception as error:  # noqa: BLE001 - an unresolvable clip just has no phrase
                    log.debug("A kept clip's job could not be found (%s)", type(error).__name__)
                    job_id = ""
            self._jobs[verdict.digest] = job_id
        wanted = [
            found
            for verdict in verdicts
            if (found := self._jobs.get(verdict.digest, "")) and found not in self._phrases
        ]
        if wanted:
            read = self._snapshots or _default_snapshots(repository)
            try:
                snapshots = read(wanted)
            except Exception as error:  # noqa: BLE001 - the job history is unreadable: no kept-clip phrases now
                log.warning(
                    "Kept-clip motion prompts could not read the job history (%s)",
                    type(error).__name__,
                )
                return []
            for job_id in wanted:
                snapshot = snapshots.get(job_id)
                self._phrases[job_id] = phrase_of_snapshot(snapshot) if snapshot else ""
        return rank(
            (self._phrases.get(self._jobs.get(verdict.digest, ""), ""), verdict)
            for verdict in verdicts
        )


__all__ = [
    "MAX_KEPT",
    "MAX_SAVED",
    "SAVE_TARGET",
    "SOURCE_KEPT",
    "SOURCE_SAVED",
    "SOURCE_SUGGESTED",
    "ClipVerdict",
    "MotionIdea",
    "MotionIdeaError",
    "MotionPromptSource",
    "clean_phrase",
    "clip_picture",
    "clip_verdicts",
    "ideas_request",
    "phrase_key",
    "phrase_of_snapshot",
    "picture_of",
    "rank",
    "read_clip_verdicts",
    "recipe_name",
    "save_motion_prompt",
    "saved_ideas",
    "style_examples",
    "suggested_ideas",
]
