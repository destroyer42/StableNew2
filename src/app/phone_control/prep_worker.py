"""PHONE-MOTION PM-1: one background slot for a phone request whose answer takes work.

``run(key, work)`` is asked again on every sync cycle until it answers. The work runs on one tracked thread at a time;
while it runs, or while another key holds the slot, ``run`` raises ``StillWorking`` so the record stays unanswered. A
finished answer (a value, or the exception the work ended in) is kept until its key asks for it, then forgotten.

Application close sets the work's ``cancel`` event. A cancelled run leaves no answer, so the request is simply made
again after a restart. The slot knows nothing about what the work does (PM-1 harvests; PM-3 is to prepare drivers).
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from src.app.phone_control.plan import StillWorking
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

#: Finished answers nobody has collected yet (a request cancelled on the phone never does).
KEEP = 32

Work = Callable[[threading.Event], Any]


class PrepWorker:
    def __init__(self, name: str = "PhonePrep") -> None:
        self._name = name
        self._lock = threading.Lock()
        self._running = ""
        self._done: OrderedDict[str, tuple[bool, Any]] = OrderedDict()

    def run(self, key: str, work: Work) -> Any:
        """The answer of ``work`` for ``key``, once there is one; else ``StillWorking``."""

        with self._lock:
            found = self._done.pop(key, None)
            if found is None and not self._running:
                self._start(key, work)
        if found is None:
            raise StillWorking
        succeeded, value = found
        if succeeded:
            return value
        raise value

    def busy(self) -> bool:
        with self._lock:
            return bool(self._running)

    def started(self, key: str) -> bool:
        """Whether ``key``'s work is running or has an answer waiting (CLIP-REVIEW CR-4 asks before it starts work)."""

        with self._lock:
            return key == self._running or key in self._done

    def _start(self, key: str, work: Work) -> None:
        """Called with the lock held. A closing application takes no new work: the request waits."""

        cancel = threading.Event()
        registry = get_thread_registry()
        remove = registry.add_shutdown_listener(cancel.set)

        def body() -> None:
            answer: tuple[bool, Any]
            try:
                answer = (True, work(cancel))
            except Exception as error:  # noqa: BLE001 - handed to the request that asked, which answers it
                answer = (False, error)
            remove()
            # One step: a request asking in between must never find the slot free and the answer not there yet.
            with self._lock:
                self._running = ""
                if answer[0] or not cancel.is_set():
                    self._done[key] = answer
                    while len(self._done) > KEEP:
                        self._done.popitem(last=False)

        self._running = key
        try:
            registry.spawn(body, name=self._name, purpose="Phone request preparation")
        except RuntimeError:
            self._running = ""
            remove()
            log.info("A phone request waits: the application is closing")


__all__ = ["KEEP", "PrepWorker"]
