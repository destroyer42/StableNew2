"""Give new, moved and changed model files their registry row in the background, while no job runs.

The registry used to learn about a checkpoint only when Model Evidence was opened. This worker lists the model folders
now and then (names, sizes and times only) and reads just the files that have no current row. It gives way as soon as a
job starts, and a file it has not reached yet keeps its "no verified hash" warning in the model list and the batch.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

from src.assets import AssetKind, AssetRegistry
from src.assets.observation import ObservedFile
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

FIRST_LOOK_SECONDS = 60.0
LOOK_SECONDS = 600.0
#: A job is running, or a file was given up for one: ask again after this long.
BUSY_SECONDS = 60.0
#: A file changed more recently than this may still be downloading or being copied.
SETTLE_SECONDS = 60.0
#: Files read together before the registry is saved; a larger file is saved on its own.
BATCH_BYTES = 1024**3
#: What one run of the app reads at most. A large library that was never read is caught up over several days.
RUN_BYTES = 64 * 1024**3
_BUSY_CHECK_SECONDS = 1.0

_FAILURES = (OSError, ValueError, RuntimeError)


class AssetCatchUp:
    def __init__(
        self,
        registry: AssetRegistry,
        *,
        busy: Callable[[], bool],
        on_checkpoints: Callable[[], object] = lambda: None,
        run_bytes: int = RUN_BYTES,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._registry = registry
        self._busy = busy
        self._on_checkpoints = on_checkpoints
        self._bytes_left = run_bytes
        self._clock = clock
        self._now = now
        self._stop = threading.Event()
        self._asked_at: float | None = None
        self._was_busy = False
        #: Files that could not be read as they are now; tried again only once they change.
        self._refused: set[tuple[str, int, int]] = set()

    def start(self) -> None:
        threads = get_thread_registry()
        threads.add_shutdown_listener(self._stop.set)
        threads.spawn(
            target=self._work, name="AssetCatchUp", purpose="Hash new model files while no job runs"
        )

    def _work(self) -> None:
        delay = FIRST_LOOK_SECONDS
        while not self._stop.wait(delay):
            try:
                delay = self.step()
            except _FAILURES as error:  # the files keep their warning; the app goes on without it
                log.warning("The model file catch-up paused (%s)", type(error).__name__)
                delay = LOOK_SECONDS

    def _give_way(self) -> bool:
        """Stop reading: the app closes or a job runs. Asked for every megabyte, so the queue is asked once a second."""

        if self._stop.is_set():
            return True
        now = self._clock()
        if self._asked_at is None or now - self._asked_at >= _BUSY_CHECK_SECONDS:
            self._asked_at, self._was_busy = now, self._busy()
        return self._was_busy

    def step(self) -> float:
        """One look at the folders. Returns the seconds until the next one."""

        if self._give_way():
            return BUSY_SECONDS
        checkpoints = False
        try:
            waiting = self._waiting()
            for batch in self._batches(waiting):
                if self._bytes_left <= 0:
                    log.info(
                        "Model file catch-up: this run's limit is reached; the rest waits for the next start"
                    )
                    break
                checkpoints |= self._read(batch)
            delay = LOOK_SECONDS
        except InterruptedError:
            delay = BUSY_SECONDS
        if checkpoints and not self._stop.is_set():
            self._on_checkpoints()
        return delay

    def _waiting(self) -> list[ObservedFile]:
        """Settled files without a current row, the newest first: that is the one about to be used."""

        latest = (self._now() - SETTLE_SECONDS) * 1e9
        files = [
            item
            for item in self._registry.files_without_evidence(cancelled=self._give_way)
            if item.mtime_ns <= latest and self._key(item) not in self._refused
        ]
        return sorted(files, key=lambda item: item.mtime_ns, reverse=True)

    @staticmethod
    def _key(item: ObservedFile) -> tuple[str, int, int]:
        return item.path, item.size, item.mtime_ns

    @staticmethod
    def _batches(files: Sequence[ObservedFile]) -> list[list[ObservedFile]]:
        batches: list[list[ObservedFile]] = []
        size = 0
        for item in files:
            if not batches or size + item.size > BATCH_BYTES:
                batches.append([])
                size = 0
            batches[-1].append(item)
            size += item.size
        return batches

    def _read(self, batch: list[ObservedFile]) -> bool:
        """Read one batch; whether a checkpoint got its row. A batch with a bad file is read one by one."""

        try:
            result = self._registry.refresh(observed_files=batch, cancelled=self._give_way)
        except (InterruptedError, TimeoutError):
            raise
        except (OSError, ValueError) as error:
            if len(batch) > 1:
                read = [
                    self._read([item]) for item in batch
                ]  # every one, not only up to the first checkpoint
                return any(read)
            self._refused.add(self._key(batch[0]))
            log.warning(
                "Model file catch-up: %s was not read (%s)", batch[0].name, type(error).__name__
            )
            return False
        finally:
            self._bytes_left -= self._registry.last_refresh.bytes_hashed
        log.info(
            "Model file catch-up: %d file(s) got a registry row, %d of them read in full",
            len(batch),
            result.hashes_computed,
        )
        return any(item.kind == AssetKind.CHECKPOINT.value for item in batch)


def start_asset_catch_up(app: Any) -> AssetCatchUp | None:
    """Start it for the running app; called once by ``src/main.py``. Without a model folder there is nothing to do."""

    from src.app.phone_control.queue_depth import jobs_running
    from src.review.review_lineage import repository_of

    repository = repository_of(app)
    registry = AssetRegistry()
    if repository is None or registry.webui_root is None:
        return None
    service = AssetCatchUp(
        registry,
        busy=lambda: jobs_running(repository),
        # The model list takes its "no verified hash" warnings from the registry when it is refreshed.
        on_checkpoints=getattr(app, "refresh_resources_from_webui", lambda: None),
    )
    service.start()
    return service


__all__ = ["AssetCatchUp", "start_asset_catch_up"]
