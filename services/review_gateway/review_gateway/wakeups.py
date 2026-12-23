"""PHONE-LATENCY: "something changed" signals that let a reader wait for news instead of asking again and again.

The PC holds its outbox read open (``/sync/v1/outbox?wait=N``) until a phone record arrives, and a phone holds its
read of one request (``/api/actions/{id}?wait=N``) until the PC's answer arrives. Both are plain reads of the same
routes behind the same authentication; nothing is pushed and the gateway still never connects to the PC.

``Wakeup`` is notified from the store's worker threads after a commit and awaited on the event loop. It keeps a
generation number: a reader takes it *before* it looks at the database and waits only while it is unchanged, so a
record committed between the look and the wait is never missed. Waiters are bounded; one more than the bound is told
to answer at once (the reader then keeps its own pace), and ``close`` releases everyone so a stop is not held up.
"""

from __future__ import annotations

import asyncio
import threading

#: The longest the PC's outbox read and a phone's answer read may be held (seconds); a longer ask is cut to these.
OUTBOX_WAIT_MAX = 25.0
ANSWER_WAIT_MAX = 20.0
#: How many reads may wait at once: one PC (two while a reader reconnects), and a few sheets of each phone (``Share``).
OUTBOX_WAITERS = 4
ANSWER_WAITERS = 32
ANSWER_WAITERS_PER_DEVICE = 8


class Wakeup:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._lock = threading.Lock()
        self._generation = 0
        self._closed = False
        self._waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Future[None]]] = set()

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def waiting(self) -> int:
        with self._lock:
            return len(self._waiters)

    def notify(self) -> None:
        """Any thread: wake every waiter (each looks again for what it waits for)."""

        with self._lock:
            self._generation += 1
            waiters, self._waiters = self._waiters, set()
        for loop, future in waiters:
            try:
                loop.call_soon_threadsafe(_settle, future)
            except RuntimeError:  # the loop has closed: nobody is waiting any more
                pass

    def close(self) -> None:
        """The listener is stopping: release every waiter now and hold no read until ``reopen``."""

        with self._lock:
            self._closed = True
        self.notify()

    def reopen(self) -> None:
        """A listener started again in the same process (the phone e2e harness restarts one) holds reads again."""

        with self._lock:
            self._closed = False

    async def wait(self, generation: int, timeout: float) -> bool:
        """Wait until notified after ``generation``, for at most ``timeout`` seconds.

        ``True`` when something changed (or the service is stopping); ``False`` on the timeout or when the waiter
        bound is reached, which tells the caller to answer with what it has.
        """

        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        entry = (loop, future)
        with self._lock:
            if self._closed or self._generation != generation:
                return True
            if len(self._waiters) >= self.limit:
                return False
            self._waiters.add(entry)
        try:
            await asyncio.wait_for(future, timeout)
            return True
        except TimeoutError:
            return False
        finally:
            with self._lock:
                self._waiters.discard(entry)


def _settle(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)


def wait_seconds(text: str | None, maximum: float) -> float:
    """The ``wait`` a reader asked for, within ``0..maximum``; anything that is not a number is no wait."""

    if not text:
        return 0.0
    try:
        asked = float(text)
    except ValueError:
        return 0.0
    if asked != asked or asked <= 0:  # NaN or nothing
        return 0.0
    return min(asked, maximum)
