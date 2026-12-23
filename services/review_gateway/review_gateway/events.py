"""PHONE-UX-20: which parts of the gateway's state have changed, for the phones' live update streams.

An event is a topic and a number, never content: the phone asks again through the endpoints it already uses, behind
the same checks. A topic is one of ``TOPICS``, or ``run/<list id>`` or ``catalog/<section>`` when the writer knows
which one. The numbers come from one growing counter that starts at the clock, so they also differ after a restart.

``Store`` raises events after its commits, from its worker threads; ``event_routes`` reads them on the event loop.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict

from .share import Share
from .wakeups import Wakeup

#: What a phone can be told about. ``lists``: the review lists; ``run``: one of them; ``status``: the PC's presence
#: and update state; ``queue``: the PC's job queue; ``actions``: phone requests; ``catalog``: the PC's lists.
TOPICS = ("lists", "run", "status", "queue", "actions", "catalog")
#: Streams open at once. A phone has one, and one more while it reconnects or has a second tab.
STREAMS_PER_DEVICE = 4
STREAMS = 24
#: Names remembered for ``run`` and ``catalog``. A reader too far behind for them is told only the topic.
NAMES = 200


class Events:
    def __init__(self) -> None:
        self._places = Share(STREAMS_PER_DEVICE, STREAMS)
        self.changed = Wakeup(self._places.bound)  # room for every stream that has a place
        self._lock = threading.Lock()
        self._last = int(time.time() * 1000)
        self._topics = dict.fromkeys(TOPICS, self._last)
        self._named: OrderedDict[str, int] = OrderedDict()
        self._forgotten = dict.fromkeys(TOPICS, 0)

    # --- writers (any thread, after the commit) -----------------------------------------------------------------

    def raised(self, *topics: str) -> None:
        if not topics:
            return
        with self._lock:
            self._last += 1
            for topic in topics:
                base, _slash, name = topic.partition("/")
                self._topics[base] = self._last
                if name:
                    self._named[topic] = self._last
                    self._named.move_to_end(topic)
                else:
                    self._forgotten[base] = self._last
            while len(self._named) > NAMES:
                topic, number = self._named.popitem(last=False)
                base = topic.partition("/")[0]
                self._forgotten[base] = max(self._forgotten[base], number)
        self.changed.notify()

    # --- readers ------------------------------------------------------------------------------------------------

    def counters(self) -> tuple[int, dict[str, int]]:
        """The latest number, and the number of every topic's last change."""

        with self._lock:
            return self._last, dict(self._topics)

    def since(self, number: int) -> tuple[int, dict[str, int]]:
        """The latest number, and what changed after ``number``: by name where every change since has one."""

        with self._lock:
            changed: dict[str, int] = {}
            for base, at in self._topics.items():
                if at <= number:
                    continue
                names = {
                    topic: seen
                    for topic, seen in self._named.items()
                    if seen > number and topic.startswith(f"{base}/")
                }
                if not names or self._forgotten[base] > number:
                    names = {base: at}
                changed.update(names)
            return self._last, changed

    # --- the bound on streams -----------------------------------------------------------------------------------

    def enter(self, device_id: str) -> bool:
        """Take a place for one stream; ``False`` when this phone has enough (``Share``)."""

        return self._places.enter(device_id)

    def leave(self, device_id: str) -> None:
        self._places.leave(device_id)

    @property
    def streams(self) -> int:
        return self._places.taken
