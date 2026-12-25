"""CHAR-TRAIN-3B1: the training pictures' service connected to this app, for the Character Training tab and the phone.

Results are taken in on one background thread at a time: it reads and hashes the new pictures and, when face match is on
and installed, works out the order of the sitting. Rating never waits for that order; without it the plan's order stays.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.app.face_match.scorer import IdentScorer, ScoreFailed, ScoreStopped
from src.app.face_match.store import FaceMatchStore
from src.app.review_gateway_ratings import default_rating_folder
from src.app.review_gateway_store import _local_state_dir
from src.characters.angle_pictures import AnglePictures
from src.characters.picture_step import PictureStep
from src.characters.training_pictures import READ_ERRORS, Scorer, TrainingPictures
from src.controller.reprocess_admission import submit_reprocess_njrs
from src.controller.review_batch_service import review_output_dir
from src.generation_profiles.characters import CharacterShelf
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)
_WORKING = threading.Lock()
#: Set when the app closes: a long scoring stops instead of holding the close up.
_CLOSING = threading.Event()


ReadEntries = Callable[[Sequence[str]], Mapping[str, Any]]


def _entries(history: Any) -> ReadEntries | None:
    """Job history's reader; the phone holds the repository itself, the window its history store."""

    for holder in (history, getattr(history, "history_store", None)):
        read: ReadEntries | None = getattr(holder, "get_job_entries", None)
        if callable(read):
            return read
    return None


def _parts(app: Any, history: Any, rating_folder: Path | None) -> dict[str, Any]:
    """What a step needs of this app; without this PC's To Rate folder everything but the rating works."""

    if rating_folder is None:
        try:
            rating_folder = default_rating_folder()
        except OSError:
            log.debug("To Rate's folder was not found; training pictures cannot be rated")
    found = history if history is not None else getattr(app, "job_service", None)
    return {
        "entries": _entries(found),
        "rating_folder": rating_folder,
        "output_dir": review_output_dir(app),
    }


def connected(
    shelf: CharacterShelf, app: Any, *, history: Any = None, rating_folder: Path | None = None
) -> TrainingPictures:
    """The training pictures' service (step 4 and 5)."""

    return TrainingPictures(shelf, **_parts(app, history, rating_folder))


def connected_angles(
    shelf: CharacterShelf, app: Any, *, history: Any = None, rating_folder: Path | None = None
) -> AnglePictures:
    """The angle pictures' service (CTW-3, step 3)."""

    return AnglePictures(shelf, **_parts(app, history, rating_folder))


def submitter(app: Any, *, surface: str) -> Callable[[Sequence[Any]], list[str]]:
    """The usual admission of Review edits; the job ids are the records' own."""

    def submit(records: Sequence[Any]) -> list[str]:
        submit_reprocess_njrs(getattr(app, "job_service", None), list(records), surface=surface)
        return [str(record.job_id) for record in records]

    return submit


def face_scorer() -> Scorer | None:
    """The app's own face match, when its switch is on and it is installed."""

    try:
        folder = _local_state_dir() / "face_match"
    except OSError:
        return None
    if not FaceMatchStore(folder).enabled():
        return None
    scorer = IdentScorer()
    if not scorer.installed():
        return None

    def score(path: Path, references: Sequence[Path]) -> float | None:
        try:
            return scorer.score(path, references, _CLOSING.is_set).score
        except ScoreFailed as error:
            raise RuntimeError("the face match could not score a picture") from error

    return score


def take_results(
    pictures: PictureStep,
    character_ids: Sequence[str],
    *,
    scorer: Callable[[], Scorer | None] = face_scorer,
) -> threading.Thread | None:
    """Take in ended jobs and answers in the background; ``None`` when a run of it is still busy."""

    if not character_ids or not _WORKING.acquire(blocking=False):
        return None

    registry = get_thread_registry()
    forget = registry.add_shutdown_listener(_CLOSING.set)

    def work() -> None:
        try:
            found = scorer()
            for character_id in character_ids:
                if _CLOSING.is_set():
                    return
                pictures.sync(character_id, found)
        except (ScoreStopped, *READ_ERRORS):  # asked again at the next look
            log.warning("The new character pictures were not taken in", exc_info=True)
        finally:
            forget()
            _WORKING.release()

    try:
        return registry.spawn(work, name="character-pictures", purpose="training pictures' results")
    except RuntimeError:  # the app is closing
        forget()
        _WORKING.release()
        return None


__all__ = ["connected", "connected_angles", "face_scorer", "submitter", "take_results"]
