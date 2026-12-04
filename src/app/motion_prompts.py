"""The one motion-prompt source of a running app, shared by the desktop Video Workflow tab and the phone (MOTION-PROMPTS).

Wiring only: saved motion prompts are the clip recipes of the app's generation profile store (PHONE-CONTROL P5), kept
through the clip recipe library (RECIPES-3 RC-0), the
kept-clip list reads the Learning evidence file and the app's job repository. See ``src.video.motion_prompt_ideas``.
"""

from __future__ import annotations

import threading
import weakref
from typing import Any

from src.video.motion_prompt_ideas import MotionPromptSource

_LOCK = threading.Lock()
_SOURCES: weakref.WeakKeyDictionary[Any, MotionPromptSource] = weakref.WeakKeyDictionary()


def recipe_shelf(app: Any) -> Any:
    """The app's clip recipe library, or ``None`` (no app, no profile store, or a StableNew from before P5).

    RC-0: the library is the one write path for clip recipes, so a motion prompt saved from the star button is
    written under the same lock, and announced to the same listeners, as one saved from the phone. It reads and
    saves as the recipe shelf does (``list_latest`` and ``save``), which is all the motion-prompt source uses.
    """

    profiles = getattr(app, "generation_profiles", None) if app is not None else None
    service = getattr(profiles, "service", None)
    if getattr(service, "video_recipes", None) is None:
        return None
    from src.app.clip_recipe_library import library_for

    return library_for(service)


def _records_path() -> Any:
    from src.learning.learning_paths import get_learning_records_path

    return get_learning_records_path(create_parent=False)


def _repository(app: Any) -> Any:
    from src.review.review_lineage import repository_of

    return repository_of(app)


def source_for(app: Any) -> MotionPromptSource:
    """The app's source, made on first use (so its kept-clip cache is shared by both surfaces)."""

    with _LOCK:
        found = _SOURCES.get(app)
        if found is None:
            ref = weakref.ref(app)
            found = MotionPromptSource(
                shelf=lambda: recipe_shelf(ref()),
                records_path=_records_path,
                repository=lambda: _repository(ref()),
            )
            _SOURCES[app] = found
        return found


__all__ = ["recipe_shelf", "source_for"]
