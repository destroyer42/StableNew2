"""Where a backend call says "this request is about to leave" and "an answer with output came back".

The transports (``src/api``, ``src/video``, ``src/image_backends``) must not know the queue, and the queue must learn both
facts before and after the one request that matters. The queue installs a recorder for the job it runs; without one,
every note is a no-op. The recorder belongs to the process, not to a thread, because a stage may send from a helper
thread and only one job runs at a time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Protocol
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)


class DispatchRecorder(Protocol):
    def sent(self, *, owned: bool) -> None: ...

    def output(self) -> None: ...


_recorder: DispatchRecorder | None = None


@contextmanager
def recording(recorder: DispatchRecorder | None) -> Iterator[None]:
    """Send every note to ``recorder`` while one job runs."""
    global _recorder
    previous, _recorder = _recorder, recorder
    try:
        yield
    finally:
        _recorder = previous


def note_sent(owned: Callable[[], bool]) -> None:
    """A generation request leaves now. ``owned`` tells whether its process belongs to StableNew and dies with it.

    Raises when the fact cannot be stored: a request that is not on record must not leave.
    """
    if _recorder is None:
        return
    try:
        dies_with_the_app = owned() is True
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        # Not provable, so it counts as a process that outlives the app.
        logger.exception("Cannot tell who owns the backend of this request")
        dies_with_the_app = False
    _recorder.sent(owned=dies_with_the_app)


def note_output() -> None:
    """A generation came back, so a picture or clip may exist from here on."""
    if _recorder is not None:
        _recorder.output()


def same_endpoint(left: str, right: str) -> bool:
    """Whether two base URLs name the same local listener (``localhost`` is 127.0.0.1)."""

    def key(url: str) -> tuple[str, str, int | None]:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return parts.scheme, "127.0.0.1" if host == "localhost" else host, parts.port

    try:
        return bool(left and right) and key(left) == key(right)
    except ValueError:
        return False
