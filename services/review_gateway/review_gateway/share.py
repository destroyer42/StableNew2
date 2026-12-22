"""GATEWAY-PHONE-SHARE: a pool of places in which every phone has its own share.

A phone takes at most ``per_device`` places. When the pool's ``total`` is taken, a phone that holds none still gets
one: pairings are bounded (``MAXIMUM_DEVICES``), so the pool stays bounded too (``bound``), and no number of phones
can keep another one out.
"""

from __future__ import annotations

import threading
from collections import Counter

#: Phones paired at once.
MAXIMUM_DEVICES = 50


class Share:
    def __init__(self, per_device: int, total: int) -> None:
        self.per_device = per_device
        self.total = total
        self._lock = threading.Lock()
        self._taken: Counter[str] = Counter()

    @property
    def bound(self) -> int:
        """The most places that can ever be taken at once."""

        return self.total + MAXIMUM_DEVICES

    @property
    def taken(self) -> int:
        with self._lock:
            return self._taken.total()

    def enter(self, device_id: str) -> bool:
        """Take one place; ``False`` when this phone has its share, or has a place already and the pool is full."""

        with self._lock:
            own = self._taken[device_id]
            if own >= self.per_device or (own and self._taken.total() >= self.total):
                return False
            self._taken[device_id] += 1
            return True

    def leave(self, device_id: str) -> None:
        with self._lock:
            self._taken[device_id] -= 1
            self._taken += Counter()  # drops phones with none left
