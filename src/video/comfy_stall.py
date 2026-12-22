# Subsystem: Video
# Role: Decide that a dispatched ComfyUI prompt is stuck, long before the workflow's full time limit.

"""Two early endings for the wait on one ComfyUI prompt (COMFY-VIDEO-STALL). No I/O: the wait loop feeds what it saw.

- The prompt is gone: ComfyUI answered, again and again for ``PROMPT_MISSING_SECONDS``, that it is in neither its queue
  nor its history. Such a prompt can never finish.
- Sampling is frozen: the progress socket is open, the sampler is between two of its steps, and the step has not moved
  for ``sampling_stall_seconds``.

Loading models, encoding, the first step of a sampler pass, decoding and saving report no sampling step, so they are
never judged; neither is a prompt that waits in the queue, or one whose progress socket is closed. The workflow's full
limit still ends those. An unanswered poll proves nothing: it restarts the first clock and does not advance the second.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from src.api.http_transport import HttpTransportError

PROMPT_MISSING_SECONDS = 60.0
#: A healthy step may be slow (an offloaded model, a context-window clip runs the model several times per step), so the
#: limit is the largest of: this floor, a quarter of the workflow's own full limit, and five times the slowest gap
#: between two steps of this prompt. A step longer than a quarter of the limit would leave no time for the rest.
SAMPLING_STALL_FLOOR_SECONDS = 600.0
SAMPLING_STALL_SHARE_OF_LIMIT = 0.25
SAMPLING_STALL_SLOWEST_STEPS = 5.0
#: One wait between two answered polls counts for at most this long, so a PC that slept is not a stall.
_MAX_COUNTED_GAP_SECONDS = 30.0


def prompt_state(
    client: Any,
    prompt_id: str,
    membership: Callable[[Any, str], str | None],
    *,
    in_history: bool = False,
) -> str:
    """``"running"``, ``"pending"``, ``"missing"`` (ComfyUI answered without it) or ``"unknown"`` (no usable answer).

    A prompt the history still knows (``in_history``) is never missing."""

    try:
        queue = client.get_queue()
    except (
        HttpTransportError,
        RuntimeError,
        ValueError,
        OSError,
    ):  # no answer does not mean the prompt is gone
        return "unknown"
    found = membership(queue, prompt_id)
    if found is not None:
        return found
    listed = isinstance(queue, Mapping) and all(
        isinstance(queue.get(key), (list, tuple)) for key in ("queue_running", "queue_pending")
    )
    return "missing" if listed and not in_history else "unknown"


def prompt_stalled(prompt_id: str, waited_seconds: float, reason: str) -> TimeoutError:
    """The failure to raise: the full limit's own exception type, so every later step treats it as that timeout."""

    return TimeoutError(
        f"Gave up on Comfy workflow prompt_id '{prompt_id}' after {waited_seconds:.0f} s: {reason}"
    )


class PromptStallWatch:
    """What the wait loop has seen of one prompt; each method returns the reason to give up, or ``None``."""

    def __init__(self, full_limit_seconds: float) -> None:
        self._base_limit = max(
            SAMPLING_STALL_FLOOR_SECONDS, SAMPLING_STALL_SHARE_OF_LIMIT * full_limit_seconds
        )
        self._missing_since: float | None = None
        self._pending = False
        self._step: tuple[str, int, int] | None = None
        self._still = 0.0
        self._slowest = 0.0
        self._last_seen: float | None = None

    @property
    def sampling_stall_seconds(self) -> float:
        return max(self._base_limit, SAMPLING_STALL_SLOWEST_STEPS * self._slowest)

    def unanswered(self) -> None:
        self._missing_since = None

    def saw_state(self, state: str, now: float) -> str | None:
        self._pending = state == "pending"
        if state != "missing":
            self._missing_since = None
            return None
        if self._missing_since is None:
            self._missing_since = now
        gone = now - self._missing_since
        if gone < PROMPT_MISSING_SECONDS:
            return None
        return f"ComfyUI no longer has it: in neither its queue nor its history for {gone:.0f} s"

    def saw_step(self, step: tuple[str, int, int] | None, now: float) -> str | None:
        """``step`` is ``ComfyPromptProgress.sampling_step()``; ``None`` when nothing can be judged."""

        gap = (
            0.0 if self._last_seen is None else min(now - self._last_seen, _MAX_COUNTED_GAP_SECONDS)
        )
        self._last_seen = now
        if step is None or self._pending:
            self._step, self._still = None, 0.0
            return None
        if step != self._step:
            if self._step is not None and step[0] == self._step[0]:
                self._slowest = max(self._slowest, self._still + gap)
            self._step, self._still = step, 0.0
            return None
        self._still += gap
        if self._still < self.sampling_stall_seconds:
            return None
        return f"sampling stopped at step {step[1]}/{step[2]}: no progress for {self._still:.0f} s"


__all__ = ["PROMPT_MISSING_SECONDS", "PromptStallWatch", "prompt_stalled", "prompt_state"]
